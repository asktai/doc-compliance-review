#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E3  门禁自检类：文件内出现网络关键字，但自身不发起联网
"""
文档合规审查助手AI合同 · 端到端冒烟测试（smoke-test）
===============================================================
用途：一条命令验证本机环境下技能链路是否可用——预处理（提取/清洗/留痕）→ 交付物产出
      （9 类型 × docx/excel/pdf）→ 结果自检，逐项打印 PASS/FAIL 并以退出码反映结果。

用法：
    python smoke-test.py [--base <工作根目录，默认取 config.json>] [--keep] [--in-base] [--full] [--fast]

    （默认）快速档：跳过 PDF 导出与 OCR 等耗时项，这些项记 SKIP、**项数不变**，
            保留链路与内容断言；实测耗时约为全量档的一半（约 40 秒 vs 90 秒）。
            **日常改动后跑这个即可**，省时省资源。
    --full    全量档：含 PDF 导出与 OCR，**装机验收与发版前请跑这一档**。
    --fast    （兼容旧用法）即快速档；因快速档已设为默认，此参数可省略、保留只为不打断旧脚本。
    --keep    保留测试产物（默认测试完成后清理临时目录）
    --in-base 把测试产物写入 <base>/输出（默认写入**系统临时目录**，不污染正式输出区）

产物隔离说明：测试产物默认落在系统临时目录（如 %TEMP%\\dcr-smoke\\_smoke-*），
即使清理被安全策略拦住，也不会混入 base/输出 这一客户文档集中区。

退出码：0=全部通过；1=存在失败（明细见输出）。
说明：本脚本不调用 AI、不联网，仅验证本地脚本链路与依赖（LibreOffice/openpyxl/python-docx）。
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
#
# 2026-12-04 补：上一行**挡不住 exec_module**。
# `sys.dont_write_bytecode` 只对 `import` 生效，而本脚本有 22 处
# `spec_from_file_location(...) + loader.exec_module(...)`——**绕过 import 机制**，
# 于是 Python 照样在 scripts/__pycache__ 写下 .pyc。
# 后果不是「多几个文件」，而是**测试互相干扰**：冒烟中途把技能目录复制成
# 「分发副本」再跑 check.py，副本里带着 __pycache__，门禁的「缓存防护」
# 于是报 1 个错 → 5 项「完整副本跑 check.py 须 0 错」类断言假红。
# 实测：连跑两次冒烟，第一轮全绿、第二轮 5 项失败——失败原因全在冒烟自己。
#
# 正解：把字节码的落盘位置整体挪到临时目录（Python 3.8+ 的 pycache_prefix）。
# 这样**无论谁 import、怎么 import**，缓存都落不到技能目录里，
# 源目录保持干净，副本也就不会被污染。
# 临时目录在脚本结束时随 --keep 判断一并清（见文末清理段）。
import os as _os_early
try:
    import tempfile as _tf_pyc
    _PYC_DIR = _tf_pyc.mkdtemp(prefix="dcr_pyc_")
    _sys.pycache_prefix = _PYC_DIR
    # **子进程也要挪走**：`sys.pycache_prefix` 只对当前进程有效，
    # 而冒烟有大量 `run([PY, ...])` 起的子进程（跑 check.py、pack.py 等）——
    # 子进程有自己的解释器，会把 .pyc 写回**技能目录**的 scripts/__pycache__。
    # 环境变量 PYTHONPYCACHEPREFIX 会被子进程继承，才是真正管住全局的那一手。
    _os_early.environ["PYTHONPYCACHEPREFIX"] = _PYC_DIR
except Exception:
    _PYC_DIR = None
import os
import sys
import json
import shutil
import argparse
import subprocess
import tempfile
import datetime
import time
import re
from collections import Counter
import hashlib

HERE = os.path.dirname(os.path.abspath(__file__))


def _read_skill_full(skill_path):
    """读「精简入口 SKILL.md ＋ 完整规范 references/full-spec.md」合并体。

    2026-12-04 入口瘦身：原 SKILL.md（262KB）拆成 ~59KB 精简入口 ＋
    逐字保留的 references/full-spec.md。冒烟里有大量断言是「某口径句在某章节」
    （1.6 禁令、二十六节快审、红字口径…），这些句子已搬到完整规范里。
    若只读入口，会「查无此文」→ 30 项假红；正确读法是合并体，与 check.py
    的 _read_skill() 完全对称。完整规范不存在时（老形态副本）退回只读入口。
    """
    parts = []
    try:
        with open(skill_path, encoding="utf-8") as f:
            parts.append(f.read())
    except OSError:
        pass
    full = os.path.join(os.path.dirname(skill_path), "references", "full-spec.md")
    if os.path.exists(full):
        with open(full, encoding="utf-8") as f:
            parts.append(f.read())
    return "\n".join(parts)


# 冒烟结果台账（运行侧生成物，不随开发侧留存；供 check.py 校验文档所写项数是否为真）
SMOKE_LEDGER = os.path.join(os.path.dirname(HERE), "core", "_smoke-baseline.json")
sys.path.insert(0, HERE)

PY = sys.executable
FAILS = []
PASSES = []
SKIPS = []


def check(name, ok, detail=""):
    (PASSES if ok else FAILS).append(name)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  —— {detail}" if detail else ""))
    return ok


def skip(name, why=""):
    """可选依赖缺失时跳过：不计入失败，避免在未装 Poppler/Tesseract 的机器上必然红灯。"""
    SKIPS.append(name)
    print(f"  [SKIP] {name}" + (f"  —— {why}" if why else ""))


SAMPLE = """# 测试用采购合同（冒烟测试样例）

甲方：某某科技有限公司
乙方：某某供应链有限公司

第一条 标的：甲方向乙方采购服务器 10 台，型号 X200，单价人民币 10000.00 元。
第二条 付款：合同签订后甲方支付全部货款。法定代表人：张三 电话 13800138000。
第三条 交付：乙方应尽快交货，甲方及时验收。
第四条 争议解决：协商不成的，向原告方所在地人民法院起诉。
第五条 本合同一式两份，双方各执一份。
"""


def build_spec(path):
    spec = {
        "name": "冒烟测试采购合同",
        "source": "冒烟测试合同",
        "report_title": "文档合规审查意见报告——冒烟测试采购合同",
        "reviewer": "SMOKE-TEST",
        "round": "1",
        "original_text": SAMPLE,
        "compare": {
            "a_label": "旧版",
            "b_label": "新版",
            "a_text": "第一条 标的：采购服务器 10 台。\n第二条 付款：签订后支付全部货款。\n第三条 交付：尽快交货。\n",
            "b_text": "第一条 标的：采购服务器 12 台。\n第二条 付款：签订后支付 30% 预付款，余款验收合格后 30 日内付清。\n"
                      "第三条 交付：收到订单后 15 个工作日内交货。\n第四条 争议解决：向被告所在地有管辖权的人民法院起诉。\n",
        },
        "clauses": [
            {
                "heading": "第二条 付款——预付全款且泄露个人信息",
                "original": "合同签订后甲方支付全部货款。法定代表人：张三 电话 13800138000。",
                "revised": "甲方于合同签订后支付合同总价30%作为预付款，余款于验收合格并收到合规发票后30日内支付；本条款中个人信息应删除或取得单独同意。",
                "rating": "★★★ 高风险",
                "basis": "《民法典》第626条、第526条；《个人信息保护法》第13条",
                "comment": "发货前付清全款，丧失先验收后付款抗辩；合同文本直接载录自然人姓名与手机号，存在个人信息泄露风险。",
            },
            {
                "heading": "第三条 交付与验收——表述不可量化",
                "original": "乙方应尽快交货，甲方及时验收。",
                "revised": "乙方应于收到订单后15个工作日内交货；甲方应于收货后7个工作日内完成验收，逾期未提出异议的视为验收合格。",
                "rating": "★★ 中风险",
                "basis": "《民法典》第601条、第621条",
                "comment": "“尽快”“及时”不可量化、不可执行，交付与验收期限均无法主张。",
            },
            {
                "heading": "第四条 争议解决——管辖约定不确定",
                "original": "协商不成的，向原告方所在地人民法院起诉。",
                "revised": "协商不成的，向被告所在地有管辖权的人民法院提起诉讼。",
                "rating": "★★ 中风险",
                "basis": "《民事诉讼法》第35条",
                "comment": "“原告方所在地”起诉前不确定，存在被认定约定不明、回归法定管辖的风险。",
            },
        ],
        # 第 10 类「模板版」：转模板 / 撰写模板 两条链路共用（缺字段时退化为条款骨架，故这里给全）
        # 版本留痕行（ver/date/变更）是模板版出件的硬要求：没有它就无法反查用的是哪版模板。
        "template": {
            "name": "设备采购合同模板（冒烟样例）",
            "placeholders": [
                {"name": "{{甲方全称}}", "meaning": "采购方主体全称", "example": "某某科技有限公司", "required": True},
                {"name": "{{设备名称}}", "meaning": "设备规格型号", "example": "XX-2000 型", "required": True},
                {"name": "{{数量}}", "meaning": "采购数量", "example": "10", "required": True},
                {"name": "{{合同金额}}", "meaning": "含税总价（大小写一致）", "example": "人民币壹佰万元整（¥1,000,000.00）", "required": True},
                {"name": "{{交付期限}}", "meaning": "收到订单后的交货天数", "example": "15 个工作日", "required": False},
            ],
            "values": {"甲方全称": "某某科技有限公司", "设备名称": "XX-2000 型", "数量": "10",
                       "合同金额": "人民币壹佰万元整（¥1,000,000.00）"},
            "body": "<!-- tpl: 设备采购合同模板 | ver: 1.0.0 | date: 2026-01-01 | 变更: 冒烟样例初版 -->\n"
                    "第一条 标的：{{甲方全称}}向乙方采购{{设备名称}} {{数量}}台。\n"
                    "第二条 价款：合同总价{{合同金额}}，含增值税专用发票。\n"
                    "第三条 交付：乙方应于收到订单后{{交付期限}}内交货。\n"
                    "{{#有第三方担保}}\n第五条 丙方为乙方履约提供连带责任保证。\n{{/有第三方担保}}\n"
                    "第四条 争议解决：协商不成的，向被告所在地有管辖权的人民法院提起诉讼。",
            "switches": {"有第三方担保": False},
            "optional": [
                {"name": "竞业限制", "scene": "涉及核心技术或渠道的交易", "advice": "我方强势时可加，弱势时不必争取"},
                {"name": "审计权", "scene": "对方掌握成本/用量数据的长期合作", "advice": "建议保留，但限定频次与提前通知期"},
            ],
            "notes": "1. 占位符填实后即为具体合同，须经执业律师复核。\n2. 每次使用前核对主体全称、金额大小写与管辖。",
        },
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    return path


def make_src_docx(path, text):
    """由纯文本（SAMPLE）生成一个 .docx 原稿，每行一段，供 --source-docx 联调原稿级修订。

    选用 SAMPLE 是因为 spec 里各条款的 original 文本本就是 SAMPLE 的子串，
    能稳定落到原稿段落、产出真正的 Word 原生修订（w:ins/w:del），而非降级。
    """
    import docx as _dx
    d = _dx.Document()
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            line = line.lstrip("#").strip()
        d.add_paragraph(line)
    d.save(path)
    return path


def run(cmd, timeout=600):
    # errors="replace"（**不是 ignore**）：被 spawn 的脚本都已自钉 stdout 为 UTF-8，正常不会有
    # 非法字节；万一真有（子脚本崩在写一半、第三方工具吐 GBK），**ignore 会把字符静默吞掉**，
    # 断言表现为"匹配不上"，而输出里连替换符都没有，`_garbled_hint` 之类的编码诊断也就无从触发
    # ——正好落回 12.5.9 说的"报错指错方向"（会被当成判据被删／脚本崩了）。replace 让字节显形。
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def head_lines(text, budget=200, max_lines=3):
    """按「整行」截断子进程输出，用来做检查项详情。

    为什么不直接 text[:90]：冒烟日志是给人看的证据，按字符硬切会把一行从中间
    切断（实例侧路径比开发侧长，同一个检查项在两侧切出来的残句还不一样，看日志
    的人会误以为字段值本身就是残缺的）。这里改为整行取舍：放得下的行完整保留，
    放不下就停下并标省略号——宁可少一行，不出残句。
    """
    out = []
    for line in (text or "").splitlines():
        line = line.rstrip()
        if not line:
            continue
        if len(out) >= max_lines or sum(len(x) for x in out) + len(line) > budget:
            out.append("…")
            break
        out.append(line)
    return " / ".join(out)


def tail_line(text, budget=90):
    """取最后一条非空行做详情（用于「最后一行才是结论」的输出）。整行不动，超长才切头。"""
    lines = [l.rstrip() for l in (text or "").splitlines() if l.strip()]
    if not lines:
        return ""
    last = lines[-1]
    return last if len(last) <= budget else "…" + last[-(budget - 1):]


# 反向注入用的跑法：**不跑整个 check.py**，只在本进程里导入副本的 check 模块、
# 直接调那一个门禁函数，再把 err()/warn() 收到的文本取出来。
# 为什么不做 `python check.py` 整个跑：check.py 有 30 多个检查，前 20 多个都要读
# 技能根的文件（SKILL.md / rules/ …），临时副本里没有，会先抛 FileNotFoundError——
# 退出码同样是 1，但报错跟被注入的门禁毫无关系，就成了「退出码对、理由错」的假过。
# 当天已经踩过一次这个坑，故这里把注入点与门禁一一对应，判据只认该门禁的专属措辞。
_INJECT_RUNNER = r'''
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("dcr_check_probe", sys.argv[1])
m = importlib.util.module_from_spec(spec)
sys.modules["dcr_check_probe"] = m
spec.loader.exec_module(m)
which = sys.argv[2]
# 第三个参数是 config 路径；不给就读副本自带的 config.json。
# （早先漏了这一步，argv[3] 越界 → 崩溃信息与门禁无关，差点又变成"退出码对、理由错"）
cfgp = sys.argv[3] if len(sys.argv) > 3 else None
try:
    if which == "online":
        data = {}
        if cfgp:
            with open(cfgp, encoding="utf-8") as f:
                data = json.load(f)
        m._check_online_gate(data)
    elif which == "net_tiers":
        m.check_net_tiers()
    elif which == "sec_matrix":
        m.check_security_matrix()
    elif which == "fmt_default":
        m._check_format_default()
    elif which == "fmt_matrix":
        m.check_format_matrix()
    elif which == "html_online":
        m.check_html_online_guard()
    elif which == "mm_source":
        m.check_mindmap_single_source()
    elif which == "ai_tells":
        m.check_ai_tells_rules()
    elif which == "ind_list":
        m._check_questionnaire_libraries()
    elif which == "ver_pre":
        m.check_version_consistency()
    elif which == "upload_conflict":
        m.check_upload_conflict_guide()
    elif which == "revision_base":
        m.check_revision_baseline()
    elif which == "notice_red":
        m.check_notice_red()
    elif which == "revision_engine":
        m.check_revision_engine()
    elif which == "quick_review":
        m.check_quick_review()
    elif which == "manifest":
        # v3.35.2：清单门禁的结论有一半落在 INFO 里（「已配置」还是「未配下载页」），
        # 只回传 errs/warns 就验不到「守卫有没有撒谎」，故下方一并回传 infos。
        m.check_manifest_version()
    else:
        m._check_no_bytecode()
except BaseException as e:
    import traceback
    print(json.dumps({"crash": repr(e), "tb": traceback.format_exc()}, ensure_ascii=False))
    sys.exit(0)
print(json.dumps({"errs": m.ERRS, "warns": m.WARNS,
                  "infos": getattr(m, "INFOS", [])}, ensure_ascii=False))
'''


def _inject_gate_tests(tmp):
    """反向注入：把门禁故意改坏，断言门禁**必须报错**（铁律 25.5.3）。

    为什么非要这一组：正向用例只能说"现在的代码是对的"，说不了"以后改坏了会被拦住"。
    不可测的承诺等于没有承诺——这正是 SECURITY.md 那次事故的根源（句子写了、没人验）。

    做法：临时目录造一个假技能目录（只拷 `scripts/`），逐项改坏后**只调对应门禁函数**，
    断言它报出了该门禁的专属措辞。不入技能目录、不改正式文件，跑完即删。
    返回 [(用例名, 是否通过, 说明)]。
    """
    out = []
    real_scripts = HERE
    base = os.path.join(tmp, "skillsim")
    tgt = os.path.join(base, "scripts")
    try:
        # 不排除 .integrity.json：安全机制登记表要验指纹基线覆盖度，
        # 副本里缺了它，门禁报的是"缺基线"而不是被注入的那一处——误报会掩盖真信号。
        shutil.copytree(real_scripts, tgt,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        # 带上 SECURITY.md：安全引擎门禁要拿文档名单与代码自标比对，
        # 副本里缺了它，门禁会报"文档缺名单"而不是被注入的那一处——误报会掩盖真信号。
        shutil.copy(os.path.join(os.path.dirname(HERE), "SECURITY.md"), base)
        # v3.32.0：带上 core/ 的去AI味两件（json 真源＋md 人读版）——
        # ai_tells 门禁要在副本里读它们；缺了会报"文件不存在"而非注入点。
        _core_dst = os.path.join(base, "core")
        os.makedirs(_core_dst, exist_ok=True)
        for _f in ("ai-tells.json", "03-ai-tells.md"):
            _src_f = os.path.join(os.path.dirname(HERE), "core", _f)
            if os.path.exists(_src_f):
                shutil.copy(_src_f, _core_dst)
        # v3.32.2：带上 SKILL.md／README.md／提示词版 与 industries/ ——
        # 行业清单咬合守卫要在副本里读这几份清单与库元数据；缺了会报"找不到清单"，
        # 与被注入的那一处混在一起，误报掩盖真信号（同上面两处的道理）。
        _root_dir = os.path.dirname(HERE)
        for _f in ("SKILL.md", "README.md", "文档合规审查助手AI合同提示词版.md"):
            _src_f = os.path.join(_root_dir, _f)
            if os.path.exists(_src_f):
                shutil.copy(_src_f, base)
        # v3.54.0 入口瘦身后：check.py 读「入口＋完整规范」合并体，
        # 副本必须带上 references/full-spec.md，否则守卫读的是残缺文本——
        # 注入改了 SKILL.md 里的锚点，守卫却因另一半缺失走了不同分支，
        # 出现「注入成功但守卫不报错」的假红。
        _fs_src = os.path.join(_root_dir, "references", "full-spec.md")
        if os.path.exists(_fs_src):
            os.makedirs(os.path.join(base, "references"), exist_ok=True)
            shutil.copy(_fs_src, os.path.join(base, "references", "full-spec.md"))
        # v3.35.2：带上 version.json 与 VERSION.md —— 清单门禁两个文件缺一就早早 return，
        # 副本里没有它们时用例会「通过」但什么都没验（假绿的典型形状）。
        for _f in ("version.json", "VERSION.md"):
            _src_f = os.path.join(_root_dir, _f)
            if os.path.exists(_src_f):
                shutil.copy(_src_f, base)
        _ind_dst = os.path.join(base, "industries")
        if os.path.isdir(os.path.join(_root_dir, "industries")):
            shutil.copytree(os.path.join(_root_dir, "industries"), _ind_dst,
                            ignore=shutil.ignore_patterns("__pycache__"))
    except Exception as e:
        return [("反向注入：准备临时副本", False, repr(e))]

    runner = os.path.join(tmp, "_inject_runner.py")
    with open(runner, "w", encoding="utf-8") as f:
        f.write(_INJECT_RUNNER)

    _gate_last = {}   # 旁路：最后一次门禁的完整结果（含 infos），供需要看"说了什么"的用例读

    def run_gate(which, cfgp=None):
        """跑单个门禁，返回 (是否崩溃说明, errs, warns)。崩溃时 errs=[崩溃说明]。"""
        cmd = [PY, runner, os.path.join(tgt, "check.py"), which]
        if cfgp:
            cmd.append(cfgp)
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"   # 别让探针自己往副本里扔 .pyc
        # Windows 下 text=True 默认按 locale（GBK）解码子进程的 UTF-8 输出，
        # JSON 最后一行直接乱码 → 「门禁无输出」，且 8 项用例全灭。
        # 两端锁死 UTF-8：这里按 UTF-8 解码，子进程端用 PYTHONIOENCODING 强制。
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300, env=env)
        txt = (r.stdout or "").strip()
        try:
            d = json.loads(txt.splitlines()[-1]) if txt else {}
        except Exception:
            d = {}
        if "crash" in d:
            # 崩溃也算失败：门禁没跑完，结论不可信。把最后一行 traceback 带进详情，便于定位。
            tb = [l for l in (d.get("tb") or "").splitlines() if l.strip()]
            return "门禁执行崩溃（%s）｜%s" % (d["crash"], tb[-1] if tb else ""), [], []
        if not d:
            # errs 必须带上说明：正向用例（断言 errs 为空）若看到 [] 会把
            # 「门禁没跑成」误判为「通过」——假绿比失败更糟。
            msg = "门禁无输出（退出码 %s）：%s" % (r.returncode, tail_line(r.stderr or r.stdout))
            return msg, [msg], []
        _gate_last["d"] = d
        return "", d.get("errs") or [], d.get("warns") or []

    def rewrite(fn, old, new):
        fp = os.path.join(tgt, fn)
        t = open(fp, encoding="utf-8").read()
        if old not in t:
            return False
        open(fp, "w", encoding="utf-8").write(t.replace(old, new, 1))
        return True

    # ① 安全引擎门禁：给一个接触文档的 E0 脚本偷塞联网调用 → ERR 里必须点名"E0 档"
    #    注：注入点故意用 `import sys as _sys`（每个脚本都有的一行），不挑业务 import，
    #    否则换个脚本就"注入点未命中"——那种失败是测试自己脆，不是门禁失效。
    ok_hit = rewrite("preprocess.py", "import sys as _sys",
                     "import sys as _sys\nimport urllib.request")
    if ok_hit:
        bad, errs, _ = run_gate("net_tiers")
        hit = any("E0 档" in m and "preprocess.py" in m for m in errs)
        out.append(("反向注入①：E0 档脚本偷加 urllib → 安全引擎门禁必须拦下",
                    hit,
                    "已报 E0 越界" if hit else ("未报；" + (bad or "errs=%s" % errs))))
        rewrite("preprocess.py", "import sys as _sys\nimport urllib.request",
                "import sys as _sys")
    else:
        out.append(("反向注入①：处理脚本偷加 urllib → 联网门禁必须拦下",
                    False, "注入点未命中（preprocess.py 里找不到 `import sys as _sys`）"))

    # ② 缓存门禁：删掉某脚本的字节码开关 → ERR 里必须点名"未在文件头关闭字节码写入"
    ok_hit = rewrite("verify.py",
                     "import sys as _sys\n_sys.dont_write_bytecode = True",
                     "import sys as _sys")
    if ok_hit:
        bad, errs, _ = run_gate("bytecode")
        hit = any("关闭字节码写入" in m and "verify.py" in m for m in errs)
        out.append(("反向注入②：删掉 verify.py 的字节码开关 → 缓存门禁必须拦下",
                    hit,
                    "已报漏写" if hit else ("未报漏写；" + (bad or "errs=%s" % errs))))
        # 还原（否则后面 ④ 对照组会把这条注入当成"副本未改坏"来判，误报）
        rewrite("verify.py", "import sys as _sys",
                "import sys as _sys\n_sys.dont_write_bytecode = True")
    else:
        out.append(("反向注入②：删掉 verify.py 的字节码开关 → 缓存门禁必须拦下",
                    False, "注入点未命中（verify.py 里找不到标准开关写法）"))

    # ③ 联网开关门禁：把出厂默认改成 true → WARN 里必须提示"设为 true"
    cfgp = os.path.join(tgt, "config.json")
    try:
        cfg = json.loads(open(cfgp, encoding="utf-8").read())
        cfg.setdefault("update", {})["check_online_by_default"] = True
        open(cfgp, "w", encoding="utf-8").write(
            json.dumps(cfg, ensure_ascii=False, indent=1))
        bad, errs, warns = run_gate("online", cfgp)
        hit = any("check_online_by_default 设为 true" in m for m in warns)
        out.append(("反向注入③：把联网开关改回 true → 必须告警（默认不发请求的承诺被打破）",
                    hit,
                    "已告警" if hit else ("未告警；" + (bad or "warns=%s" % warns))))
        # 立即还原：后面 ④ 对照组会跑安全机制登记表，M4 要读同一个 config.json，
        # 不还原就会报"默认会自己发请求"——那是本条注入的残留，不是新信号。
        cfg["update"]["check_online_by_default"] = False
        open(cfgp, "w", encoding="utf-8").write(
            json.dumps(cfg, ensure_ascii=False, indent=1))
    except Exception as e:
        out.append(("反向注入③：把联网开关改回 true → 必须告警", False, repr(e)))

    def rewrite_doc(old, new):
        """改副本根上的 SECURITY.md（安全机制门禁要拿它做文档咬合与完备性反查）。"""
        fp = os.path.join(base, "SECURITY.md")
        t = open(fp, encoding="utf-8").read()
        if old not in t:
            return False
        open(fp, "w", encoding="utf-8").write(t.replace(old, new, 1))
        return True

    def case(name, hit, hit_detail, miss_detail):
        out.append((name, hit, hit_detail if hit else miss_detail))

    # ⑤ 锚点型加固（v3.23.4 复盘实测①）：只验"函数还在"是不够的——
    #    把私有库判据行掏空，M7 必须红（旧写法照样全绿）。
    #    v3.47.12：判据从 check_security() 挪到 _private_rule_rows() 后，注入点同步换到
    #    该函数的首列 ID 正则（不再用「行内含 PR-\d+」的旧写法）。
    _priv_needle = r"PR-\d+|[A-Za-z]\w*@private"
    if rewrite("check.py", _priv_needle, "XXX"):
        bad, errs, _ = run_gate("sec_matrix")
        hit = any("M7" in m and "判据行" in m for m in errs)
        case("反向注入⑤：掏空 _private_rule_rows() 的首列 ID 判据 → M7 必须红",
             hit, "已报 M7 判据行丢失", "未报；" + (bad or "errs=%s" % errs))
        rewrite("check.py", "XXX", _priv_needle)
    else:
        out.append(("反向注入⑤：掏空私有库判据行 → M7 必须红", False, "注入点未命中"))

    def rewrite_doc_all(old, new):
        fp = os.path.join(base, "SECURITY.md")
        t = open(fp, encoding="utf-8").read()
        if old not in t:
            return False
        open(fp, "w", encoding="utf-8").write(t.replace(old, new))
        return True

    # ⑥ 文档咬合加固（复盘实测②）：整条承诺被弱化到文档里查不到 → M4 必须红。
    #    旧写法是单个关键词 `in` 全文：把「默认关」改成「可关」后，
    #    "默认"在别处仍出现 17 次，门禁照样全绿——拿"词在别处"冒充"承诺还在"。
    #    注意本条验的是**承诺整条消失**；只弱化其中一处（总述与分述并存）仍不会红，
    #    那是第 25 条的活儿——咬合防"文档没说"，不防"文档说弱了"，已在铁律 27.3.4 写明。
    if rewrite_doc_all("默认关", "可关"):
        bad, errs, _ = run_gate("sec_matrix")
        hit = any("M4" in m for m in errs)
        case("反向注入⑥：把「默认关」弱化成「可关」→ 文档咬合必须红",
             hit, "已报 M4 找不到承诺句", "未报；" + (bad or "errs=%s" % errs))
        rewrite_doc_all("可关", "默认关")
    else:
        out.append(("反向注入⑥：弱化文档承诺 → M4 必须红", False, "注入点未命中"))

    # ⑦ 完备性反查（复盘实测③）：删掉认领表里 T4 一行 → 必须有承诺无人认领。
    if rewrite_doc("| T4 无执行策略绕过 | M14 | 机械 |\n", ""):
        bad, errs, _ = run_gate("sec_matrix")
        hit = any("T4" in m and ("无人认领" in m or "认领" in m) for m in errs)
        case("反向注入⑦：删掉认领表 T4 一行 → 完备性反查必须红",
             hit, "已报 T4 无人认领", "未报；" + (bad or "errs=%s" % errs))
        rewrite_doc("| T9 输出隔离与限权 | M6 | 机械 |",
                    "| T4 无执行策略绕过 | M14 | 机械 |\n| T9 输出隔离与限权 | M6 | 机械 |")
    else:
        out.append(("反向注入⑦：删认领表一行 → 反查必须红", False, "注入点未命中"))

    # ⑧ M13 脱敏口径：把纯本地链路的默认口径降成审查用的 6 类 → 涉密文档漏脱。
    if rewrite("local-only.py", "_d.ALL_TYPES if _d else", "_d.REVIEW_TYPES if _d else"):
        bad, errs, _ = run_gate("sec_matrix")
        hit = any("M13" in m for m in errs)
        case("反向注入⑧：纯本地链路默认口径降成 6 类 → M13 必须红",
             hit, "已报 M13 口径被降", "未报；" + (bad or "errs=%s" % errs))
        rewrite("local-only.py", "_d.REVIEW_TYPES if _d else", "_d.ALL_TYPES if _d else")
    else:
        out.append(("反向注入⑧：降低脱敏默认口径 → M13 必须红", False, "注入点未命中"))

    # ⑨ M14 无执行策略绕过：塞进一条要求绕过 PowerShell 的调用 → 必须红。
    # 注入串**拼接构造**：检查器自己若把"策略名＋Bypass"按连续形态写进源码（含注释），
    # M14 判据会把 smoke-test.py 也报成绕过面——检查器自指，本项目第三次踩，
    # 且这次是**注释里的完整串**命中的，注释也算源码。
    _bypass = "powershell -Execution" + "Policy Bypass -File x.ps1"
    if rewrite("preprocess.py", "import sys as _sys",
               'import sys as _sys\n_BYPASS = "%s"' % _bypass):
        bad, errs, _ = run_gate("sec_matrix")
        hit = any("M14" in m for m in errs)
        case("反向注入⑨：引入执行策略绕过调用 → M14 必须红",
             hit, "已报 M14 存在绕过面", "未报；" + (bad or "errs=%s" % errs))
        rewrite("preprocess.py",
                'import sys as _sys\n_BYPASS = "%s"' % _bypass,
                "import sys as _sys")
    else:
        out.append(("反向注入⑨：引入执行策略绕过 → M14 必须红", False, "注入点未命中"))

    # ⑰⑱ 修订基线口径（v3.47.13）：第 11 题「修订基线」曾是运行时现场塞入的追问，
    #     选项写成甲/乙/丙中文序号，与 1–10 题的 A/B/C 不同形。守卫须两头拦：
    #     把字母选项改回中文天干必须报「中文序号」，删掉默认档必须报「默认档」。
    #     注：放在 ⑩ 组之前——⑩ 会用一份假 SKILL.md 覆盖副本，届时 revision_base
    #     读不到 1.0.3 段会报「缺落点」，与注入点无关（假红）。这里用真 SKILL.md。
    #     rewrite() 拼的是 scripts/ 子目录，SKILL.md 在副本根，故这两条手动读写。
    def _rw_skill(old, new):
        """改副本里含锚点的那份文档（入口瘦身后锚点可能在 SKILL.md 或 full-spec.md）。

        check.py 读「入口＋完整规范」合并体，改任一份都能触发守卫；
        锚点在哪就改哪，命中不了才判「注入点未命中」。
        """
        # 入口瘦身后，不少锚点在**入口与完整规范里各有一份**（如菜单 X 项）。
        # 门禁读「入口＋完整规范」合并体，只改一份另一份仍在 → 守卫不报错、
        # 注入测试假红。故两块文件里凡出现 old 全部替换。
        hit = False
        for rel in ("SKILL.md", os.path.join("references", "full-spec.md")):
            fp = os.path.join(base, rel)
            if not os.path.exists(fp):
                continue
            t = open(fp, encoding="utf-8").read()
            if old in t:
                open(fp, "w", encoding="utf-8").write(t.replace(old, new))
                hit = True
        return hit

    if _rw_skill("A 全部接受后再审", "甲 全部接受后再审"):
        bad, errs, _ = run_gate("revision_base")
        hit = any("中文序号" in m for m in errs)
        case("反向注入⑰：修订基线选项改回中文天干 → 序号守卫必须拦下",
             hit, "已报中文序号选项", "未报；" + (bad or "errs=%s" % errs))
        _rw_skill("甲 全部接受后再审", "A 全部接受后再审")
    else:
        out.append(("反向注入⑰：修订基线选项注入 → 序号守卫必须拦下", False, "注入点未命中"))

    if _rw_skill("未指定按 C", "未指定按 D"):
        bad, errs, _ = run_gate("revision_base")
        hit = any("默认档" in m for m in errs)
        case("反向注入⑱：修订基线默认档改错 → 守卫必须拦下",
             hit, "已报默认档没了", "未报；" + (bad or "errs=%s" % errs))
        _rw_skill("未指定按 D", "未指定按 C")
    else:
        out.append(("反向注入⑱：修订基线默认档注入 → 守卫必须拦下", False, "注入点未命中"))

    # ⑲⑳ 非正文提示红字（v3.47.14）：守卫须两头拦——删掉 make-docx.py 的保存前调用
    #     必须报「未在保存前调用」，提示语固定句改成自拟变体必须报「固定句…不一致」。
    #     同样放在 ⑩ 组假 SKILL.md 覆盖之前，否则守卫读不到 SKILL.md 口径会假红。
    if rewrite("make-docx.py", "paint_notice_red(docobj)", "_noop_notice(docobj)"):
        bad, errs, _ = run_gate("notice_red")
        hit = any("未在保存前调用" in m for m in errs)
        case("反向注入㉚：删红字保存前调用 → 守卫必须拦下",
             hit, "已报未调用", "未报；" + (bad or "errs=%s" % errs))
        rewrite("make-docx.py", "_noop_notice(docobj)", "paint_notice_red(docobj)")
    else:
        out.append(("反向注入㉚：红字调用注入 → 守卫必须拦下", False, "注入点未命中"))

    if rewrite("make-docx.py",
               'NOTICE_HINT = "仅为提示语，正式版须删除本段提示语！"',
               'NOTICE_HINT = "仅为提示，正式稿删除本段红色字体"'):
        bad, errs, _ = run_gate("notice_red")
        hit = any("固定句" in m and "不一致" in m for m in errs)
        case("反向注入㉛：提示语固定句改自拟变体 → 守卫必须拦下",
             hit, "已报固定句不一致", "未报；" + (bad or "errs=%s" % errs))
        rewrite("make-docx.py",
                'NOTICE_HINT = "仅为提示，正式稿删除本段红色字体"',
                'NOTICE_HINT = "仅为提示语，正式版须删除本段提示语！"')
    else:
        out.append(("反向注入㉛：提示语变体注入 → 守卫必须拦下", False, "注入点未命中"))

    # ㉜㉝ 保真修订引擎（v3.47.15）：未改动内容被整段删除重写（使用者实证截图）——
    #     机制归集第 37 号引擎＋三道审计闸＋硬阻断。注入点同样在 ⑩ 组之前
    #     （假 SKILL.md 覆盖后 revision_engine 读不到真口径会报缺项，与注入无关的假红）。
    if rewrite("make-docx.py", "meta_leak_violations(spec)", "_leak_violations(spec)"):
        bad, errs, _ = run_gate("revision_engine")
        hit = any("meta_leak_violations(spec)" in m for m in errs)
        case("反向注入㉜：删元语混入审计挂点 → 引擎守卫必须拦下",
             hit, "已报审计①挂点缺失", "未报；" + (bad or "errs=%s" % errs))
        rewrite("make-docx.py", "_leak_violations(spec)", "meta_leak_violations(spec)")
    else:
        out.append(("反向注入㉜：删元语审计挂点 → 必须拦下", False, "注入点未命中"))

    if rewrite("revision-engine.py", "def reject_all_text(", "def _reject_all_text_disabled("):
        bad, errs, _ = run_gate("revision_engine")
        hit = any("reject_all_text(" in m for m in errs)
        case("反向注入㉝：引擎删「拒绝全部修订」重建 → 守卫必须拦下",
             hit, "已报 reject_all_text 缺失", "未报；" + (bad or "errs=%s" % errs))
        rewrite("revision-engine.py", "def _reject_all_text_disabled(",
                "def reject_all_text(")
    else:
        out.append(("反向注入㉝：删 reject_all_text → 必须拦下", False, "注入点未命中"))

    # ㉞㉟ 快速审查合同（v3.47.16）：新入口最容易「做了没接上」——
    #     菜单点了没正文规则，或正文写了但菜单点不到。注入点仍放在 ⑩ 组假 SKILL.md
    #     覆盖之前（否则读不到真 SKILL.md，报的是「缺章节」而非注入本身）。
    if _rw_skill("X. 快速审查合同", "X. 快审合同（已停用）"):
        bad, errs, _ = run_gate("quick_review")
        hit = any("菜单缺 X 项" in m for m in errs)
        case("反向注入㉞：删菜单 X 项 → 快速审查守卫必须拦下",
             hit, "已报菜单缺 X 项", "未报；" + (bad or "errs=%s" % errs))
        _rw_skill("X. 快审合同（已停用）", "X. 快速审查合同")
    else:
        out.append(("反向注入㉞：删菜单 X 项 → 必须拦下", False, "注入点未命中"))

    if _rw_skill("不走保真捷径", "可放宽保真（快审不必走三道闸）"):
        bad, errs, _ = run_gate("quick_review")
        hit = any("不走保真捷径" in m for m in errs)
        case("反向注入㉟：把「快审不放宽保真」改成可放宽 → 守卫必须拦下",
             hit, "已报不走保真捷径缺失", "未报；" + (bad or "errs=%s" % errs))
        _rw_skill("可放宽保真（快审不必走三道闸）", "不走保真捷径")
    else:
        out.append(("反向注入㉟：改「不走保真捷径」→ 必须拦下", False, "注入点未命中"))

    # ⑩–⑬ 格式缺省（v3.25.7）：代码默认只出 WORD 是有意的，但必须是**明示的缺省**，
    #    不能是静默的。守卫一旦失效，症状不是报错而是"用户拿到一份 WORD 还以为只有这一种"。
    #    副本根要先造一份 SKILL.md：格式门禁读不到「**文件格式（5 种」那一节就直接 return，
    #    注入再狠也全绿——"副本缺文件"造成的假绿，比门禁失效更难发现（本轮实测踩过一次）。
    _skill_ok = True
    try:
        with open(os.path.join(base, "SKILL.md"), "w", encoding="utf-8") as _f:
            _f.write("## 十一、交付格式\n\n"
                     "**文件格式（7 种：WORD／MD／Excel／HTML／PDF／PPT／思维导图）**\n\n"
                     "格式由开场清单第 9 项收集，不选或回「默认」→ 仅 WORD。\n\n"
                     "格式是产出前必收项：清单被跳过或该项未答时，产出前必须问一次，"
                     "用户回「默认」或直接回车即按 WORD 出，但这一问本身不能省。\n")
    except Exception as e:
        _skill_ok = False
        out.append(("反向注入⑩–⑬：准备副本 SKILL.md", False, repr(e)))

    def rewrite_root(fn, old, new):
        """改副本根上的文档（格式门禁要拿 SKILL.md 与代码缺省值对账）。"""
        fp = os.path.join(base, fn)
        try:
            t = open(fp, encoding="utf-8").read()
        except Exception:
            return False
        if old not in t:
            return False
        open(fp, "w", encoding="utf-8").write(t.replace(old, new, 1))
        return True

    if _skill_ok:
        # ⑩ 兜底值悄悄放宽到 5 种，文档却仍写「仅 WORD」——说的比给的少
        # v3.31.0：FORMAT_FALLBACK 搬到 format-engine.py（格式家族真源），注入点随代码搬家。
        # 注入点不跟着搬，断言就变成「注入点未命中」——冒烟会红，但红的是冒烟自己，
        # 不是被守卫抓住，等于守卫失守却看不出来（正是 v3.30.0 修过的同类假信号）。
        if rewrite("format-engine.py", 'FORMAT_FALLBACK = "docx"',
                   'FORMAT_FALLBACK = "docx,md,excel,html,pdf"'):
            bad, errs, _ = run_gate("fmt_default")
            hit = any("文档说的比给的少" in m for m in errs)
            case("反向注入⑩：默认格式悄悄放宽到 5 种 → 文档仍写「仅 WORD」必须红",
                 hit, "已报文档说的比给的少", "未报；" + (bad or "errs=%s" % errs))
            rewrite("format-engine.py", 'FORMAT_FALLBACK = "docx,md,excel,html,pdf"',
                    'FORMAT_FALLBACK = "docx"')
        else:
            out.append(("反向注入⑩：放宽 FORMAT_FALLBACK → 必须红", False, "注入点未命中"))

        # ⑪ 文档删掉「必须问」——缺省不许不声不响，这是 v3.25.6 立的规矩
        if rewrite_root("SKILL.md", "必须问", "必须-问"):
            bad, errs, _ = run_gate("fmt_default")
            hit = any("必须问" in m for m in errs)
            case("反向注入⑪：SKILL 删掉「产出前必须问一次」→ 格式门禁必须红",
                 hit, "已报缺省未要求询问", "未报；" + (bad or "errs=%s" % errs))
            rewrite_root("SKILL.md", "必须-问", "必须问")
        else:
            out.append(("反向注入⑪：删「必须问」→ 必须红", False, "注入点未命中"))

        # ⑫ 兜底值塞进文档压根没登记过的格式名
        if rewrite("format-engine.py", 'FORMAT_FALLBACK = "docx"', 'FORMAT_FALLBACK = "docx,xyz"'):
            bad, errs, _ = run_gate("fmt_default")
            hit = any("未登记" in m and "xyz" in m for m in errs)
            case("反向注入⑫：兜底值塞入未登记格式 xyz → 文档与代码分家必须红",
                 hit, "已报 xyz 未登记", "未报；" + (bad or "errs=%s" % errs))
            rewrite("format-engine.py", 'FORMAT_FALLBACK = "docx,xyz"', 'FORMAT_FALLBACK = "docx"')
        else:
            out.append(("反向注入⑫：塞未登记格式 → 必须红", False, "注入点未命中"))

        # ⑬ 哨兵丢失：default 改回固定值后，再也分不清「用户没指定」与「用户显式写了 docx」，
        #    缺省尾注永不触发；而文档与代码字面仍一致，这正是 v3.25.6 之前门禁从不报错的原因。
        if rewrite("make-docx.py", '"--formats", default=None,', '"--formats", default="docx",'):
            bad, errs, _ = run_gate("fmt_default")
            hit = any("哨兵" in m for m in errs)
            case("反向注入⑬：--formats 哨兵 default=None 改回固定值 → 必须红",
                 hit, "已报哨兵丢失", "未报；" + (bad or "errs=%s" % errs))
            rewrite("make-docx.py", '"--formats", default="docx",', '"--formats", default=None,')
        else:
            out.append(("反向注入⑬：哨兵改回固定值 → 必须红", False, "注入点未命中"))

        # ⑭ 帮助串漏登一个格式键（v3.28.0）：--formats 帮助串是格式数真源，
        #    漏写一键 → 格式数静默少数、文档承诺对不上。check_format_matrix 第 3 条必须拦。
        if rewrite("make-docx.py", "excel,pdf,html,pptx,mindmap,image（不写则仅",
                   "excel,pdf,html,pptx,mindmap（不写则仅"):
            bad, errs, _ = run_gate("fmt_matrix")
            hit = any("帮助串" in m and "不一致" in m for m in errs)
            case("反向注入⑭：--formats 帮助串漏写 mindmap → 格式矩阵必须红",
                 hit, "已报帮助串与 FORMAT_ALL 不一致", "未报；" + (bad or "errs=%s" % errs))
            rewrite("make-docx.py", "excel,pdf,html,pptx,mindmap（不写则仅",
                    "excel,pdf,html,pptx,mindmap,image（不写则仅")
        else:
            out.append(("反向注入⑭：帮助串漏登 → 必须红", False, "注入点未命中"))

        # ⑮ 白名单外 CDN 域混入（v3.28.0）：在线版外链只许 HTML_CDN_ALLOW 三域，
        #    偷加一个域就是「离线零外部资源」承诺的暗门。check_html_online_guard 第 ④ 条必须拦。
        if rewrite("format-engine.py", "HTML_CDN_ALLOW = (",
                   "HTML_CDN_ALLOW = (\"evil.example.com\","):
            bad, errs, _ = run_gate("html_online")
            hit = any("白名单" in m and ("以外" in m or "不一致" in m) for m in errs)
            case("反向注入⑮：白名单混入 evil.example.com → HTML 在线守卫必须红",
                 hit, "已报白名单违规", "未报；" + (bad or "errs=%s" % errs))
            rewrite("format-engine.py", 'HTML_CDN_ALLOW = ("evil.example.com",',
                    "HTML_CDN_ALLOW = (")
        else:
            out.append(("反向注入⑮：白名单外域 → 必须红", False, "注入点未命中"))

        # ⑯ 精要入口另起一套渲染（v3.30.0）：把 export_summary_mindmap 的 svg 调用换掉，
        #    模拟"两入口各写一套渲染器"——check_mindmap_single_source 必须拦。
        # v3.31.0：精要入口 export_summary_mindmap 整体搬进 format-engine.py，注入点随之搬。
        if rewrite("format-engine.py",
                   "write(mindmap_svg(title_txt, nodes))",
                   'write("<svg/>")'):
            bad, errs, _ = run_gate("mm_source")
            hit = any("导图单一真源" in m and "未调用" in m for m in errs)
            case("反向注入⑯：精要入口改用自建 SVG 渲染 → 导图单一真源必须红",
                 hit, "已报两入口分家", "未报；" + (bad or "errs=%s" % errs))
            rewrite("format-engine.py", 'write("<svg/>")', "write(mindmap_svg(title_txt, nodes))")
        else:
            out.append(("反向注入⑯：精要入口另起渲染 → 必须红", False, "注入点未命中"))

        # ⑰ image 子格式写坏（v3.32.0）：IMAGE_TYPES 混入不认识的扩展名 → 格式矩阵第 7 条必须拦。
        if rewrite("format-engine.py", 'IMAGE_TYPES = ("png", "jpg", "webp", "gif", "svg", "ico")',
                   'IMAGE_TYPES = ("png", "jpg", "webp", "gif", "svg", "bmp")'):
            bad, errs, _ = run_gate("fmt_matrix")
            hit = any("IMAGE_TYPES 含不认识" in m for m in errs)
            case("反向注入⑰：image 子格式混入 bmp → 格式矩阵必须红",
                 hit, "已报 IMAGE_TYPES 越界", "未报；" + (bad or "errs=%s" % errs))
            rewrite("format-engine.py", 'IMAGE_TYPES = ("png", "jpg", "webp", "gif", "svg", "bmp")',
                    'IMAGE_TYPES = ("png", "jpg", "webp", "gif", "svg", "ico")')
        else:
            out.append(("反向注入⑰：image 子格式写坏 → 必须红", False, "注入点未命中"))

        # ⑱ --image-formats 插到 --formats 之前：数字口径守卫的惰性正则会把子格式
        #    当成格式清单（8 被读成 6）——格式矩阵第 7d 条必须拦。
        src_mk = open(os.path.join(tgt, "make-docx.py"), encoding="utf-8").read()
        moved = src_mk.replace('    ap.add_argument("--formats", default=None,',
            '    ap.add_argument("--image-formats", default=None, help="x")\n'
            '    ap.add_argument("--formats", default=None,', 1)
        if moved != src_mk:
            open(os.path.join(tgt, "make-docx.py"), "w", encoding="utf-8").write(moved)
            bad, errs, _ = run_gate("fmt_matrix")
            hit = any("--image-formats" in m and ("必须声明在" in m or "不一致" in m) for m in errs)
            case("反向注入⑱：--image-formats 插到 --formats 之前 → 格式矩阵必须红",
                 hit, "已报参数顺序违规", "未报；" + (bad or "errs=%s" % errs))
            open(os.path.join(tgt, "make-docx.py"), "w", encoding="utf-8").write(src_mk)
        else:
            out.append(("反向注入⑱：参数顺序颠倒 → 必须红", False, "注入点未命中"))

        # ⑲ 去AI味规则库计数漂移（v3.32.0）：md 写的条数与 json 实算不一致 → 必须拦。
        if True:
            # 改副本 core/03-ai-tells.md 的条数声明
            _md = os.path.join(base, "core", "03-ai-tells.md")
            _msrc = open(_md, encoding="utf-8").read()
            _mbad = _msrc.replace("规则组数：6 组／**规则条数**：54 条",
                                  "规则组数：6 组／**规则条数**：50 条", 1)
            if _mbad != _msrc:
                open(_md, "w", encoding="utf-8").write(_mbad)
                bad, errs, _ = run_gate("ai_tells")
                hit = any("去AI味规则库" in m and "50 条" in m for m in errs)
                case("反向注入⑲：去AI味规则库条数漂移（54→50）→ 必须红",
                     hit, "已报条数不一致", "未报；" + (bad or "errs=%s" % errs))
                open(_md, "w", encoding="utf-8").write(_msrc)
            else:
                out.append(("反向注入⑲：规则库条数漂移 → 必须红", False, "注入点未命中"))

        # ⑳ 去AI味规则库组名漂移：md 组标题与 json 组名不一致 → 必须拦。
        _md = os.path.join(base, "core", "03-ai-tells.md")
        _msrc = open(_md, encoding="utf-8").read()
        _mbad = _msrc.replace("### A · 空洞套话", "### A · 空话套语", 1)
        if _mbad != _msrc:
            open(_md, "w", encoding="utf-8").write(_mbad)
            bad, errs, _ = run_gate("ai_tells")
            hit = any("组标题" in m and "不一致" in m for m in errs)
            case("反向注入⑳：去AI味 md 组标题与 json 组名漂移 → 必须红",
                 hit, "已报组名不一致", "未报；" + (bad or "errs=%s" % errs))
            open(_md, "w", encoding="utf-8").write(_msrc)
        else:
            out.append(("反向注入⑳：规则库组名漂移 → 必须红", False, "注入点未命中"))

        # ㉑ 行业清单名称漂移（v3.32.2）：README 把「建筑地产」写成「房地产」→ 必须拦。
        #    这正是用户实测报「建筑行业库没有显示出来」的那一处，守不住就等于没修。
        #    注意：注入⑩–⑬ 会把副本根的 SKILL.md **换成一小段假的**（格式门禁只读其中一节），
        #    而行业清单门禁要读真的 SKILL.md 三处清单——故先恢复真件，否则报的是
        #    「找不到 4. 加载库」而不是被注入的那一处（误报掩盖真信号）。
        try:
            shutil.copy(os.path.join(os.path.dirname(HERE), "SKILL.md"), base)
            shutil.copy(os.path.join(os.path.dirname(HERE), "README.md"), base)
        except Exception as e:
            out.append(("反向注入㉑㉒：恢复副本真文档", False, repr(e)))
        _rd = os.path.join(base, "README.md")
        _rsrc = open(_rd, encoding="utf-8").read()
        _rbad = _rsrc.replace("制造业·建筑地产）", "制造业·房地产）", 1)
        if _rbad != _rsrc:
            open(_rd, "w", encoding="utf-8").write(_rbad)
            bad, errs, _ = run_gate("ind_list")
            hit = any("行业清单咬合" in m and "建筑地产" in m for m in errs)
            case("反向注入㉑：README 行业名「建筑地产」写成「房地产」→ 必须红",
                 hit, "已报漏列建筑地产", "未报；" + (bad or "errs=%s" % errs))
            open(_rd, "w", encoding="utf-8").write(_rsrc)
        else:
            out.append(("反向注入㉑：行业名漂移 → 必须红", False, "注入点未命中"))

        # ㉒ 行业清单顺序漂移：名称都在，但顺序变了 → 必须拦（题号会指向不同的库）。
        _rbad = _rsrc.replace(
            "（医药·食品·新零售·新媒体·新能源·人力资源·医疗卫生·制造业·建筑地产）",
            "（建筑地产·医药·食品·新零售·新媒体·新能源·人力资源·医疗卫生·制造业）", 1)
        if _rbad != _rsrc:
            open(_rd, "w", encoding="utf-8").write(_rbad)
            bad, errs, _ = run_gate("ind_list")
            hit = any("行业清单咬合" in m and "顺序" in m for m in errs)
            case("反向注入㉒：README 行业清单顺序错位 → 必须红",
                 hit, "已报顺序不一致", "未报；" + (bad or "errs=%s" % errs))
            open(_rd, "w", encoding="utf-8").write(_rsrc)
        else:
            out.append(("反向注入㉒：行业顺序漂移 → 必须红", False, "注入点未命中"))

    # ㉓㉔ 预写未来版本号（H-20）：注释里提前写死下一版，是最难发现的一类漂移——
    #      等真升版时它自己就对上了，全程无一处报错。判据只认「同 major 内 +1」。
    #      版本号必须运行期算出来再拼：写死字面量的话，将来真升到那一版，用例会**自动失效
    #      变假绿**——「用例自己会过期」比没有用例更危险。
    _skm = re.search(r"(?m)^version:\s*(\d+)\.(\d+)\.(\d+)\s*$",
                     open(os.path.join(base, "SKILL.md"), encoding="utf-8").read())
    if _skm:
        _a, _b, _c = (int(x) for x in _skm.groups())
        _future = "v%d.%d.%d" % (_a, _b, _c + 1)   # 同 major 内 +1：预写的典型形状
        _alien = "v%d.9.9" % (_a + 6)              # 跨 major 占位：与真预写不同形，不该被抓
        _vp = os.path.join(tgt, "version.py")
        _vorig = open(_vp, encoding="utf-8").read()
        try:
            with open(_vp, "w", encoding="utf-8") as _f:
                _f.write(_vorig + "\n# probe: %s\n" % _future)
            bad, errs, _ = run_gate("ver_pre")
            hit = any("预写漂移" in m and _future in m for m in errs)
            case("反向注入㉓：脚本注释预写下一版版本号 → 必须红",
                 hit, "已报预写漂移", "未报；" + (bad or "errs=%s" % errs))

            # 对照：同位置换成跨 major 的占位版本 → 必须**不报**。
            # 只验「改坏了会报」不够：一个见谁都咬的判据同样能通过上面那条，
            # 而它落地当天就会把测试固件里的占位版本全部打红，逼人加白名单。
            with open(_vp, "w", encoding="utf-8") as _f:
                _f.write(_vorig + "\n# probe: %s\n" % _alien)
            bad, errs, _ = run_gate("ver_pre")
            hit2 = not any("预写漂移" in m for m in errs)
            case("反向注入㉔（对照）：跨 major 占位版本不得误判为预写",
                 hit2, "未误报", "误报；" + (bad or "errs=%s" % errs))
        finally:
            with open(_vp, "w", encoding="utf-8") as _f:
                _f.write(_vorig)
    else:
        out.append(("反向注入㉓：预写版本号判据 → 必须红", False, "注入点未命中"))

    # ㉘㉙ 上传冲突排查的入口与示例（2026-11-30，上传技能包报 17416 时暴露的缺口）：
    #      §7.4 早就写对了，但它在「七、升级与卸载」章下，而上传失败的第一反应该是
    #      「六、故障排查（安装向）」——那张表里没有这一行，等于没写。入口补进表后在此咬住。
    #      注入前先从源恢复真件：本组之前的注入会改写 SKILL.md/README，
    #      带着别人打瘸的副本跑，报的可能是另一处，命中就成了假绿。
    _tp = os.path.join(base, "安装使用教程.md")
    try:
        shutil.copy(os.path.join(os.path.dirname(HERE), "安装使用教程.md"), _tp)
    except Exception as e:                                      # noqa: BLE001
        out.append(("反向注入㉘㉙：恢复教程真件", False, repr(e)))
    _tsrc = open(_tp, encoding="utf-8").read()

    _tbad = re.sub(r"(?m)^\| 上传报 `17416[^\n]*\n", "", _tsrc, count=1)
    if _tbad != _tsrc:
        open(_tp, "w", encoding="utf-8").write(_tbad)
        bad, errs, _ = run_gate("upload_conflict")
        hit = any("17416" in m and "故障排查" in m for m in errs)
        case("反向注入㉘：故障排查表删掉 17416 行 → 必须红",
             hit, "已报入口缺口", "未报；" + (bad or "errs=%s" % errs))
        open(_tp, "w", encoding="utf-8").write(_tsrc)
    else:
        out.append(("反向注入㉘：17416 表行 → 必须红", False, "注入点未命中"))

    _tbad2 = _tsrc.replace("already at version <库里那一份的版本>",
                           "already at version 3.0.0", 1)
    if _tbad2 != _tsrc:
        open(_tp, "w", encoding="utf-8").write(_tbad2)
        bad, errs, _ = run_gate("upload_conflict")
        hit = any("写死" in m for m in errs)
        case("反向注入㉙：§7.4 报错示例写死版本号 → 必须红（示例会过期）",
             hit, "已报示例写死", "未报；" + (bad or "errs=%s" % errs))
        open(_tp, "w", encoding="utf-8").write(_tsrc)
    else:
        out.append(("反向注入㉙：写死版本示例 → 必须红", False, "注入点未命中"))

    # ㉕—㉗ 版本清单门禁的三态（v3.35.2）
    # 起因：清单校验原先只有「占位／其他」两分支——**空值掉进 else，被报成「下载页已配置」**。
    # 一个什么都没配的清单，门禁却给出"已配置"的结论；这比不查更坏（铁律 §28：守卫不能撒谎）。
    # 三条成组：空值→未配（㉕）、填了→已配置（㉖ 反证"见谁都报未配"）、占位→警告（㉗ 防改造中丢掉旧判据）。
    _mp = os.path.join(tgt, "..", "version.json")
    _morig = ""
    try:
        import json as _json5
        with open(_mp, encoding="utf-8") as _f:
            _morig = _f.read()
        _mdoc = _json5.loads(_morig)

        def _set_page(val):
            _mdoc.setdefault("latest", {})["download_page"] = val
            _mdoc["latest"]["files"] = {}
            with open(_mp, "w", encoding="utf-8") as _f:
                _f.write(_json5.dumps(_mdoc, ensure_ascii=False, indent=2))

        def _infos_of():
            return " ".join(_gate_last.get("d", {}).get("infos") or [])

        _set_page("")
        run_gate("manifest")
        _i5 = _infos_of()
        out.append(("反向注入㉕：清单未配下载页 → 门禁须报「未配下载页」，不得说「已配置」",
                    ("未配下载页" in _i5) and ("下载页已配置" not in _i5),
                    "info=%s" % (_i5[:90] or "（无）")))

        _set_page("https://example.invalid/releases")
        run_gate("manifest")
        _i6 = _infos_of()
        out.append(("反向注入㉖（对照）：清单填了下载页 → 门禁须报「已配置」",
                    "下载页已配置" in _i6, "info=%s" % (_i6[:90] or "（无）")))

        _set_page("https://github.com/<your-org>/x/releases")
        _, _, _w7 = run_gate("manifest")
        out.append(("反向注入㉗：清单下载页仍是占位地址 → 必须警告",
                    any("占位地址" in m for m in _w7),
                    "warns=%s" % ("；".join(_w7)[:90] or "（无）")))
    except Exception as e:
        out.append(("反向注入㉕—㉗：版本清单三态", False, repr(e)))
    finally:
        if _morig:
            with open(_mp, "w", encoding="utf-8") as _f:
                _f.write(_morig)

    # ④ 对照组：副本**没改坏**时两个门禁都必须零 ERR。
    #    为什么要这一组：只验"改坏了会报"还不够——一个见谁报谁的门禁同样能通过 ①②③。
    #    必须同时证明"没改坏时不报"，才能说明报错是被注入的那一处触发的。
    bad, errs, _ = run_gate("online")
    bad2, errs2, _ = run_gate("bytecode")
    bad3, errs3, _ = run_gate("net_tiers")
    bad4, errs4, _ = run_gate("sec_matrix")
    bad5, errs5, _ = run_gate("fmt_default")
    bad6, errs6, _ = run_gate("fmt_matrix")
    bad7, errs7, _ = run_gate("html_online")
    bad8, errs8, _ = run_gate("mm_source")
    bad9, errs9, _ = run_gate("fmt_matrix")      # 含 image 第 7 条
    bad10, errs10, _ = run_gate("ai_tells")
    bad11, errs11, _ = run_gate("ind_list")
    bad12, errs12, _ = run_gate("ver_pre")
    clean = not (errs or errs2 or errs3 or errs4 or errs5 or errs6 or errs7 or errs8 or errs9
                 or errs10 or errs11 or errs12)
    out.append(("反向注入④（对照）：副本未改坏时十二个门禁必须零报错",
                clean,
                "均零报错" if clean
                else ("误报：" + (bad or bad2 or bad3 or bad4 or bad5 or bad6 or bad7 or bad8
                                 or str(errs + errs2 + errs3 + errs4 + errs5 + errs6 + errs7
                                        + errs8 + errs9 + errs10 + errs11 + errs12)))))

    shutil.rmtree(tmp, ignore_errors=True)
    return out


def main():
    ap = argparse.ArgumentParser(description="文档合规审查助手AI合同·端到端冒烟测试")
    ap.add_argument("--base", default=None, help="工作根目录（默认取 config.json 的 base_dir）")
    ap.add_argument("--keep", action="store_true", help="保留测试产物")
    ap.add_argument("--in-base", action="store_true",
                    help="把测试产物写入 <base>/输出（默认写入系统临时目录，避免污染正式输出区）")
    ap.add_argument("--full", action="store_true",
                    help="全量档：含 PDF 导出与 OCR（默认快速档，跳过这些耗时项）")
    ap.add_argument("--fast", action="store_true",
                    help="（兼容旧用法）快速档；已设为默认，可省略")
    a = ap.parse_args()
    # 默认即快速档（日常省资源），--full 才是全量；--fast 保留以便旧脚本/文档不失效
    a.fast = not a.full

    try:
        import _config as _cfgmod
        cfg = _cfgmod.load()
        base = a.base or _cfgmod.workdir(cfg, "base_dir")
        tools = {k: _cfgmod.tool_available(cfg, k) for k in ("soffice", "pdftotext", "pdftoppm", "tesseract")}
    except Exception as e:
        cfg, base, tools = {}, os.path.join(os.getcwd(), "文档合规审查报告"), {}
        print("[smoke] 配置加载异常，使用默认目录：", e)

    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    # 默认写入系统临时目录：测试产物不得混入 base/输出（客户文档集中区）。
    if a.in_base:
        work = os.path.join(base, "输出", f"_smoke-{ts}")
    else:
        work = os.path.join(tempfile.gettempdir(), "dcr-smoke", f"_smoke-{ts}")
    os.makedirs(work, exist_ok=True)
    print("=" * 62)
    print("文档合规审查助手AI合同 · 端到端冒烟测试")
    print("模式：", "快速档（PDF/OCR/老格式转换 记为 SKIP，项数不变）；跑全量档请加 --full"
          if a.fast else "全量档（含 PDF 导出与 OCR）")
    print("工作目录：", work)
    print("=" * 62)

    # --- 0. 依赖自检 ---
    print("\n[0] 依赖自检")
    for m in ("docx", "openpyxl"):
        try:
            __import__(m)
            check(f"Python 依赖 {m}", True)
        except Exception as e:
            check(f"Python 依赖 {m}", False, str(e))
    for k, ok in tools.items():
        if k == "soffice":
            check("外部依赖 LibreOffice（必需：doc 转换 / PDF 导出）", ok, "缺失时 doc 类文件无法预处理")
        else:
            check(f"外部依赖 {k}（可选）", ok, "缺失仅影响 PDF/扫描件功能")

    # --- 1. 预处理链路 ---
    print("\n[1] 预处理链路（提取→清洗→留痕）")
    src = os.path.join(work, "冒烟测试合同.md")
    with open(src, "w", encoding="utf-8") as f:
        f.write(SAMPLE)
    src_sha = hashlib.sha256(open(src, "rb").read()).hexdigest()
    pp = run([PY, os.path.join(HERE, "preprocess.py"), src, "--base", base, "--out", os.path.join(work, "预处理")])
    check("preprocess.py 执行", pp.returncode == 0, (pp.stderr or "")[-160:] if pp.returncode else "")
    pre_out = os.path.join(work, "预处理", "冒烟测试合同")
    clean = os.path.join(pre_out, "text", "冒烟测试合同.clean.txt")
    check("生成清洗文本 text/*.clean.txt", os.path.exists(clean))
    if os.path.exists(clean):
        txt = open(clean, encoding="utf-8").read()
        check("清洗文本非空且含关键内容", len(txt) > 100 and "服务器" in txt, f"{len(txt)} 字符")
    check("生成元数据 meta/*.json（含 sha256/异常标记）",
          os.path.exists(os.path.join(pre_out, "meta", "冒烟测试合同.json")))
    check("原始文件留痕 raw/", os.path.exists(os.path.join(pre_out, "raw", "冒烟测试合同.md")))
    # 安全机制「不改原件」的**行为判据**（25.6：能证明"没做"优于"能证明没写"）。
    # 只在源码里 grep "有没有写回源文件" 证明不了运行时真的没写——跑完比一次 sha256 才算数。
    now_sha = hashlib.sha256(open(src, "rb").read()).hexdigest()
    check("安全机制：处理前后源文档 sha256 不变（产物一律新建，原件零写入）",
          now_sha == src_sha, "前 %s… 后 %s…" % (src_sha[:12], now_sha[:12]))

    # --- 1.5 真实文件链路（随包自检样本：Word 含敏感信息 / 扫描型 PDF / 图片合同）---
    print("\n[1.5] 真实文件链路（samples/ 下自检样本）")
    sdir = os.path.join(os.path.dirname(HERE), "samples")
    ocr_ok = bool(tools.get("pdftoppm")) and bool(tools.get("tesseract"))
    cases = [
        ("敏感信息示例.docx", "Word 含敏感信息", ["智元科技", "12,800.00"], False, False),
        ("扫描件示例.pdf", "扫描型 PDF（无文字层）", ["设备维护服务合同", "违约金"], True, False),
        ("图片合同示例.jpg", "图片格式合同", ["采购合同", "质保"], True, False),
        ("合同比对A版.docx", "合同 A 版（docx）", ["软件开发服务合同", "贰拾捌万元"], False, False),
        ("合同比对B版.doc", "合同 B 版（.doc 老格式）", ["软件开发服务合同", "叁拾贰万元"], False, True),
    ]
    sample_out = os.path.join(work, "样本预处理")
    if not any(os.path.exists(os.path.join(sdir, c[0])) for c in cases):
        # 自检样本缺失时（如使用者只保留提示词版）：逐项 SKIP 而非 FAIL，总项数保持一致（便于对齐报告）
        for fn, label, kws, need_ocr, need_soffice in cases:
            skip(f"样本存在：{label}", "未找到 samples/ 下的自检样本（已被移除）")
            skip(f"{label} 预处理执行", "无样本目录")
            skip(f"{label} 取出可审文本", "无样本目录")
            skip(f"{label} 内容可识别（关键词命中）", "无样本目录")
    else:
        for fn, label, kws, need_ocr, need_soffice in cases:
            p = os.path.join(sdir, fn)
            if not check(f"样本存在：{label}", os.path.exists(p), "" if os.path.exists(p) else fn):
                continue
            tip = "（需 Poppler + Tesseract）" if need_ocr else "（需 LibreOffice 转换 .doc）"
            if a.fast and need_ocr:   # 只跳 OCR（耗时大头）；.doc 转换保留，以保住 A/B 比对链路
                # 跳过项须与全量档**逐项一一对上**，否则两档总数不守恒，
                # 而 check.py 的项数守卫默认「两档一致」，文档写哪个数都会漂。
                # 全量档此用例真正 check 的是 3 项：预处理执行 / 取出可审文本 /
                # 内容可识别（「提取并可审」不是独立 check，故此处也不记）。
                for sub in ("预处理执行", "取出可审文本", "内容可识别（关键词命中）"):
                    skip(f"{label} {sub}", "快速档已跳过（耗时项；跑全量档加 --full）")
                continue
            # 缺依赖时也按三项逐项 SKIP（与快速档／样本缺失分支同形）。
            # v3.47.12 前这两条只记 1 项「提取并可审」，而依赖齐全时是 3 项，
            # 于是同一份技能 Windows 上跑 390、Linux 上跑 396——README 写哪个都不对，
            # 使用者拿到「差 6 项」的报告只会以为包有问题。项数守恒优先于日志好看。
            if need_ocr and not ocr_ok:
                for sub in ("预处理执行", "取出可审文本", "内容可识别（关键词命中）"):
                    skip(f"{label} {sub}", "可选依赖缺失（Poppler + Tesseract），补齐后重跑")
                continue
            if need_soffice and not tools.get("soffice"):
                for sub in ("预处理执行", "取出可审文本", "内容可识别（关键词命中）"):
                    skip(f"{label} {sub}", "依赖缺失（LibreOffice 转换 .doc），补齐后重跑")
                continue
            r = run([PY, os.path.join(HERE, "preprocess.py"), p, "--out", sample_out])
            if not check(f"{label} 预处理执行", r.returncode == 0,
                         (r.stderr or "")[-160:] if r.returncode else ""):
                continue
            base = os.path.splitext(fn)[0]
            cl = os.path.join(sample_out, base, "text", base + ".clean.txt")
            if not check(f"{label} 取出可审文本", os.path.exists(cl) and os.path.getsize(cl) > 60,
                         f"{os.path.getsize(cl)} 字节" if os.path.exists(cl) else "未生成 clean.txt"):
                continue
            t = open(cl, encoding="utf-8", errors="ignore").read()
            check(f"{label} 内容可识别（关键词命中）", any(k in t for k in kws), f"{len(t)} 字符")

    # --- 1.6 脱敏链路（对样本提取文本实跑，校验真实敏感信息被替换）---
    print("\n[1.6] 脱敏链路（敏感信息样本）")
    cl = os.path.join(sample_out, "敏感信息示例", "text", "敏感信息示例.clean.txt")
    if not os.path.exists(cl):
        for n in ("desensitize.py 执行（样本）", "样本脱敏：手机号已去除", "样本脱敏：身份证号已去除"):
            skip(n, "无清洗文本（自检样本缺失，或前置提取失败）")
    else:
        dsout = os.path.join(work, "样本脱敏")
        os.makedirs(dsout, exist_ok=True)
        masked = os.path.join(dsout, "敏感信息示例.masked.txt")   # --out 是文件路径，不是目录
        r = run([PY, os.path.join(HERE, "desensitize.py"), "mask", cl,
                 "--out", masked, "--map", os.path.join(dsout, "map.json")])
        check("desensitize.py 执行（样本）", r.returncode == 0,
              (r.stderr or "")[-160:] if r.returncode else "")
        if os.path.exists(masked):
            mt = open(masked, encoding="utf-8", errors="ignore").read()
            check("样本脱敏：手机号已去除", "13800138000" not in mt)
            check("样本脱敏：身份证号已去除", "110101199001011234" not in mt)
        else:
            check("样本脱敏：产出脱敏文本", False, "未见输出文件")

    # --- 1.7 比对链路（A/B 两版样本 → 文件比对报告，兼验 .doc 老格式可比对）---
    print("\n[1.7] 比对链路（合同 A/B 两版样本）")
    ta = os.path.join(sample_out, "合同比对A版", "text", "合同比对A版.clean.txt")
    tb = os.path.join(sample_out, "合同比对B版", "text", "合同比对B版.clean.txt")
    if not (os.path.exists(ta) and os.path.exists(tb)):
        for n in ("make-docx.py 比对执行（样本 A/B）",
                  "比对报告：差异条数 ≥ 8",
                  "比对报告：命中实质改动（价款/仲裁/知识产权）"):
            skip(n, "无两份清洗文本（自检样本缺失，或前置提取失败）")
    else:
        cdir = os.path.join(work, "样本比对")
        os.makedirs(cdir, exist_ok=True)
        sp = os.path.join(cdir, "spec-ab.json")
        with open(sp, "w", encoding="utf-8") as f:
            json.dump({"name": "软件开发服务合同", "source": "合同比对A版",
                       "report_title": "文档合规审查意见报告——软件开发服务合同",
                       "reviewer": "SMOKE-TEST", "round": "1",
                       "original_text": "样本比对测试用占位文本。", "clauses": []},
                      f, ensure_ascii=False, indent=2)
        cout = os.path.join(cdir, "out")
        r = run([PY, os.path.join(HERE, "make-docx.py"), sp,
                 "--reviewer", "SMOKE-TEST", "--types", "diff", "--formats", "md",
                 "--out", cout, "--cmp-a", ta, "--cmp-b", tb])
        check("make-docx.py 比对执行（样本 A/B）", r.returncode == 0,
              (r.stderr or "")[-160:] if r.returncode else "")
        mds = []
        if os.path.isdir(cout):
            mds = [x for x in os.listdir(cout) if x.lower().endswith(".md")]
        if not mds:
            check("比对报告：产出 markdown", False, "未见输出文件")
        else:
            body = open(os.path.join(cout, mds[0]), encoding="utf-8", errors="ignore").read()
            m = re.search(r"共\s*(\d+)\s*处差异", body)
            n = int(m.group(1)) if m else 0
            check("比对报告：差异条数 ≥ 8", n >= 8, f"检出 {n} 处")
            hits = [k for k in ("叁拾贰万元", "仲裁", "知识产权") if k in body]
            check("比对报告：命中实质改动（价款/仲裁/知识产权）", len(hits) == 3,
                  f"命中 {len(hits)}/3")

    # --- 1.8 降级通道（未装 LibreOffice 时的 python-docx 直读兜底）---
    print("\n[1.8] 降级通道（python-docx 直读 docx）")
    try:
        import preprocess as _pp
        nd = os.path.join(sdir, "合同比对A版.docx")
        if not os.path.exists(nd):
            skip("python-docx 直读 docx（降级通道可用）", "无 A 版样本（自检样本缺失）")
        else:
            native = _pp.extract_docx_native(nd)
            check("python-docx 直读 docx（降级通道可用）",
                  "软件开发服务合同" in native and "贰拾捌万元" in native,
                  f"{len(native)} 字符")
    except Exception as e:
        check("python-docx 直读 docx（降级通道可用）", False, repr(e))

    # --- 2. 交付物链路 ---
    print("\n[2] 交付物链路（10 类型 × docx/excel/html/pdf/pptx/mindmap）")
    spec = build_spec(os.path.join(work, "spec.json"))
    outdir = os.path.join(work, "交付物")
    fmts = ("docx,excel,html" if a.fast
            else "docx,excel,html,pdf,pptx,mindmap")   # --fast 跳过 PDF 导出（耗时大头）
    # v3.29.0：mindmap 默认只出 SVG；全量档加 --mindmap-html/--mindmap-png 验证三形态
    mk = run([PY, os.path.join(HERE, "make-docx.py"), spec,
              "--reviewer", "SMOKE-TEST", "--ts", datetime.datetime.now().strftime("%Y%m%d-%H%M"),
              "--formats", fmts, "--comments", "--out", outdir,
              "--types", "tracked,reportc,clean,redline,report,masked,original,diff,compare,template"]
             + ([] if a.fast else ["--mindmap-html", "--mindmap-png"]))
    check("make-docx.py 执行", mk.returncode == 0, (mk.stdout or "")[-300:] if mk.returncode else "")
    produced = sorted(os.listdir(outdir)) if os.path.isdir(outdir) else []
    # 注：本综合用例未传 --source-docx，故类型 1 修订版会按设计降级为 5 红线标记修订版
    # （二者去重），下方只核验实际产物；类型 1 的原生修订粒度改由 [2.x] 有原稿场景单独验证。
    kinds = ["红线标记修订版", "清洁版", "审查意见报告",
             "原文脱敏版", "原文照录版", "文件比对报告", "新旧比对", "模板版"]
    for k in kinds:
        check(f"产出 {k}.docx", any(k in f and f.endswith(".docx") and "批注版" not in f for f in produced))
    check("产出 审查意见批注版.docx（类型 5，--comments 兼容开关）",
          any("批注版" in f and f.endswith(".docx") for f in produced))

    # 格式缺省尾注（v3.25.7）：不指定 --formats 时，出件后必须留一句"还有四种可勾选"；
    # 显式指定则不许再啰嗦——两种情形出的文件一模一样，区别只在**用户有没有被问过**。
    _ts = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    _od = os.path.join(work, "格式缺省")
    _k = [PY, os.path.join(HERE, "make-docx.py"), spec, "--reviewer", "SMOKE-TEST",
          "--ts", _ts, "--types", "tracked", "--out", _od]
    _a = run(_k)
    _oa = _a.stdout or ""
    check("格式缺省：未指定 --formats 时出件后必须提示其余可勾选格式",
          _a.returncode == 0 and "本次未指定 --formats" in _oa, tail_line(_oa))
    _b = run(_k + ["--formats", "docx"])
    _ob = _b.stdout or ""
    check("格式缺省（对照）：显式指定 --formats docx 时不再提示",
          _b.returncode == 0 and "本次未指定 --formats" not in _ob, tail_line(_ob))
    check("产出 Excel（.xlsx）", any(f.endswith(".xlsx") for f in produced))
    # 无 --source-docx 时 1 修订版降级为 5 红线标记修订版（去重），故实出 9 类 HTML
    check("产出 HTML（.html，9 类全覆盖：无原稿时 1 降级为 4）",
          sum(1 for f in produced if f.endswith(".html")) >= 9)
    # --- v3.28.0：PPT 讲解版与思维导图（一物两件）；快速档 fmts 不含 pptx/mindmap，须 skip 保持项数守恒 ---
    # 项数守恒铁律：快速档的每条 skip 必须与全量档的每条 check **逐条同名一一对应**。
    # 早期写法用一条 skip（「思维导图三形态」）顶掉全量档四条 check，导致 fast 比 full 少 4 项，
    # 而 check_smoke_count 会拿 fast 的 total 去比文档——两档不再守恒时它就误报。此处改为一一对应。
    if a.fast:
        skip("产出 PPT 讲解版（.pptx，仅 3/8/9 三类）", "快速档已跳过（跑全量档加 --full）")
        skip("PPT 不套原稿操作件（1/2/4/5/6/7 无 .pptx）", "快速档已跳过")
        skip("产出 思维导图 SVG（默认静态形态，3/8/9/10 四类）", "快速档已跳过（跑全量档加 --full）")
        skip("产出 思维导图 HTML（--mindmap-html，四类）", "快速档已跳过")
        skip("产出 思维导图 PNG（--mindmap-png 兜底，四类）", "快速档已跳过")
        skip("导图覆盖集外无产物（原稿操作件无导图）", "快速档已跳过")
        skip("导图 HTML 自检（可折叠树/零外链）", "快速档已跳过")
        skip("导图 SVG 自检（合法标记/零外链/含内容）", "快速档已跳过")
    else:
        check("产出 PPT 讲解版（.pptx，仅 3/8/9 三类）",
              sum(1 for f in produced if f.endswith(".pptx")) == 3)
        _orig_ops = ("修订版", "清洁版", "红线", "批注版", "脱敏", "照录")
        check("PPT 不套原稿操作件（1/3/4/5/6/7 无 .pptx）",
              not any(f.endswith(".pptx") and any(k in f for k in _orig_ops) for f in produced))
        # v3.29.0：mindmap 默认 SVG；--mindmap-html/--mindmap-png 开关追加（本跑已带，验三形态各 4 件）
        check("产出 思维导图 SVG（默认静态形态，2/8/9/10 四类）",
              sum(1 for f in produced if f.endswith(".svg") and "思维导图" in f) == 4)
        check("产出 思维导图 HTML（--mindmap-html，四类）",
              sum(1 for f in produced if f.endswith(".html") and "思维导图" in f) == 4)
        check("产出 思维导图 PNG（--mindmap-png 兜底，四类）",
              sum(1 for f in produced if f.endswith(".png") and "思维导图" in f) == 4,
              f"实出 {sum(1 for f in produced if f.endswith('.png') and '思维导图' in f)} 张")
        check("导图覆盖集外无产物（原稿操作件无导图）",
              not any(f.endswith((".svg", ".png")) and any(k in f for k in _orig_ops) for f in produced))
        _mm_html = next((os.path.join(outdir, f) for f in produced
                         if f.endswith(".html") and "思维导图" in f and "审查意见报告" in f), None)
        ok_mm = False
        if _mm_html and os.path.isfile(_mm_html):
            try:
                mh = open(_mm_html, encoding="utf-8").read()
                ok_mm = ("mm-node" in mh and "addEventListener" in mh
                         and 'src="http' not in mh and 'href="http' not in mh)
            except Exception:
                ok_mm = False
        check("导图 HTML 自检（可折叠树/零外链）", ok_mm)
        _mm_svg = next((os.path.join(outdir, f) for f in produced
                        if f.endswith(".svg") and "思维导图" in f and "审查意见报告" in f), None)
        ok_svg = False
        if _mm_svg and os.path.isfile(_mm_svg):
            try:
                sv = open(_mm_svg, encoding="utf-8").read()
                ok_svg = (sv.lstrip().startswith("<svg") and "</svg>" in sv
                          and "http" not in sv.replace('xmlns="http://www.w3.org/2000/svg"', "")
                          and "审查" in sv)
            except Exception:
                ok_svg = False
        check("导图 SVG 自检（合法标记/零外链/含内容）", ok_svg)
    if a.fast:
        skip("产出 思维导图 PNG（matplotlib，300dpi）", "快速档已跳过（跑全量档加 --full）")
        skip("思维导图 PNG 位图自检（魔数/体积）", "快速档已跳过")
    else:
        _pngs = [f for f in produced if f.endswith(".png") and "思维导图" in f]
        check("产出 思维导图 PNG（matplotlib，300dpi）", len(_pngs) == 4,
              f"实出 {len(_pngs)} 张")
        if _pngs:
            _p0 = os.path.join(outdir, _pngs[0])
            ok_png = (open(_p0, "rb").read(8) == b"\x89PNG\r\n\x1a\n"
                      and os.path.getsize(_p0) > 20 * 1024)
            check("思维导图 PNG 位图自检（魔数/体积）", ok_png)
        else:
            check("思维导图 PNG 位图自检（魔数/体积）", False, "无 PNG 可检")
    # PPT 内容级自检（可解析、页数、页脚免责）
    _pp = next((os.path.join(outdir, f) for f in produced
                if f.endswith(".pptx") and "审查意见报告" in f), None)
    if a.fast:
        skip("PPT 可解析且页脚带免责（python-pptx）", "快速档已跳过")
    else:
        ok_ppt, why_ppt = False, "无 pptx 可检"
        if _pp and os.path.isfile(_pp):
            try:
                from pptx import Presentation as _P
                _prs = _P(_pp)
                _txt = "\n".join(sh.text_frame.text
                                 for sl in _prs.slides
                                 for sh in sl.shapes if sh.has_text_frame)
                ok_ppt = len(_prs.slides._sldIdLst) >= 3 and "不构成法律意见" in _txt
                why_ppt = f"{len(_prs.slides._sldIdLst)} 页"
            except Exception as e:
                ok_ppt, why_ppt = False, repr(e)
        check("PPT 可解析且页脚带免责（python-pptx）", ok_ppt, why_ppt)
    # 在线增强版（--html-online）：外链域必须 ⊆ HTML_CDN_ALLOW 白名单（运行时读真源）
    _ol_dir = os.path.join(work, "在线HTML")
    _ol = run([PY, os.path.join(HERE, "make-docx.py"), spec,
               "--reviewer", "SMOKE-TEST", "--ts", datetime.datetime.now().strftime("%Y%m%d-%H%M"),
               "--formats", "html", "--types", "report", "--html-online", "--out", _ol_dir])
    _ol_hosts, _ol_ok = set(), False
    if _ol.returncode == 0 and os.path.isdir(_ol_dir):
        _ol_files = [x for x in os.listdir(_ol_dir) if x.endswith(".html")]
        if _ol_files:
            _oh = open(os.path.join(_ol_dir, _ol_files[0]), encoding="utf-8").read()
            _ol_hosts = set(re.findall(r'(?:src|href)="https?://([^/"]+)', _oh))
            import importlib.util as _ilu
            _spec_m = _ilu.spec_from_file_location("_mk_probe", os.path.join(HERE, "make-docx.py"))
            _mk_m = _ilu.module_from_spec(_spec_m)
            try:
                _spec_m.loader.exec_module(_mk_m)
                _allow = set(_mk_m.HTML_CDN_ALLOW)
            except Exception:
                _allow = {"cdn.jsdelivr.net", "fonts.googleapis.com", "fonts.gstatic.com"}
            _ol_ok = _ol_hosts <= _allow and '<nav class="toc">' in _oh and bool(_ol_hosts)
    check("HTML 在线增强版仅引用白名单 CDN 域（核心交互仍内联）", _ol_ok,
          f"外链域 {_ol_hosts or '无'}")
    hp = next((os.path.join(outdir, f) for f in produced
               if f.endswith(".html") and "审查意见报告" in f), None)
    ok_html = False
    if hp and os.path.isfile(hp):
        try:
            h = open(hp, encoding="utf-8").read()
            # 单文件自检：目录导航 + 三色风险标签 + 打印按钮 + 零外部资源
            ok_html = ('<nav class="toc">' in h and 'class="risk r' in h
                       and 'id="btn-print"' in h
                       and 'src="http' not in h and 'href="http' not in h)
        except Exception:
            ok_html = False
    check("HTML 单文件自检（目录/三色标签/打印按钮/零外链）", ok_html)
    if a.fast:
        skip("产出 PDF（.pdf，依赖 LibreOffice）", "快速档已跳过（跑全量档加 --full）")
    else:
        check("产出 PDF（.pdf，依赖 LibreOffice）", any(f.endswith(".pdf") for f in produced))

    # --- 2.x 降级链 1→4 与 原稿级修订粒度（v3.26.15 新增；v3.27.0 编号随 3/4/5 互换更新）---
    print("\n[2.x] 降级链 1→4（无原稿→红线标记修订版）· 原稿级修订粒度（有原稿）")
    _xdir = os.path.join(work, "降级链")
    # (a) 无 --source-docx：类型 1 必须按设计降级为 5 红线标记修订版（不得冒充原稿修改）
    _xmk = run([PY, os.path.join(HERE, "make-docx.py"), spec,
                "--reviewer", "SMOKE-TEST", "--ts", datetime.datetime.now().strftime("%Y%m%d-%H%M"),
                "--formats", "docx,md", "--out", _xdir, "--types", "tracked,report"])
    check("降级链：make-docx 执行（tracked+report，无 --source-docx）", _xmk.returncode == 0, (_xmk.stderr or "")[-200:])
    _xprod = sorted(os.listdir(_xdir)) if os.path.isdir(_xdir) else []
    _x_has_rl = any("红线标记修订版" in f and "批注版" not in f and f.endswith(".docx") for f in _xprod)
    _x_has_tr = any("修订版" in f and "红线" not in f and "批注版" not in f and f.endswith(".docx") for f in _xprod)
    _x_has_rp = any("审查意见报告" in f and f.endswith(".docx") for f in _xprod)
    check("降级链：1 降级为 4（产出 红线标记修订版，且文件名带 -准原稿 档位标记）",
          _x_has_rl and any("-准原稿" in f for f in _xprod), "产出：" + "/".join(_xprod[:3]))
    check("降级链：修订版未产出（无原稿不得冒充原稿修改）", not _x_has_tr, "/".join(_xprod[:3]))
    check("降级链：审查意见报告(2) 不受影响，照常产出", _x_has_rp)
    # (b) 有 --source-docx（由 SAMPLE 生成可匹配原稿）：类型 1 必须产出真正的 Word 原生修订
    _sdir_x = os.path.join(work, "src_sample.docx")
    make_src_docx(_sdir_x, SAMPLE)
    # 注意：本目录须与 [3.z] 原稿级修订块的 rout（work/原稿修订）区分，
    # 二者都跑「tracked + --source-docx」，make-docx 不清理输出目录，
    # 若同名则 [3.z] 的 _tr[0] 会误取本块用 SAMPLE 生成的「修订版」。
    _gdir = os.path.join(work, "原稿修订_有原稿")
    _gmk = run([PY, os.path.join(HERE, "make-docx.py"), spec,
                "--reviewer", "SMOKE-TEST", "--ts", datetime.datetime.now().strftime("%Y%m%d-%H%M"),
                "--formats", "docx", "--out", _gdir, "--source-docx", _sdir_x,
                "--types", "tracked"])
    check("原稿级修订：make-docx 执行（tracked + --source-docx）", _gmk.returncode == 0, (_gmk.stderr or "")[-200:])
    _gprod = sorted(os.listdir(_gdir)) if os.path.isdir(_gdir) else []
    _g_tr = [x for x in _gprod if "修订版" in x and "红线" not in x and "批注版" not in x and x.endswith(".docx")]
    _g_rl = [x for x in _gprod if "红线标记修订版" in x and x.endswith(".docx")]
    check("原稿级修订：产出 修订版（原稿级，无 -准原稿 档位标记）",
          bool(_g_tr) and not _g_rl and not any("-准原稿" in x for x in _g_tr), "/".join(_gprod[:3]))
    try:
        import zipfile as _zf2
        _tf = _g_tr[0]
        with _zf2.ZipFile(os.path.join(_gdir, _tf)) as _z2:
            _dx2x = _z2.read("word/document.xml").decode("utf-8")
        _segs = re.findall(r"<w:(?:ins|del) [^>]*>(.*?)</w:(?:ins|del)>", _dx2x, re.S)
        _lens = [len("".join(re.findall(r"<w:(?:t|delText)[^>]*>(.*?)</w:(?:t|delText)>", s, re.S)))
                 for s in _segs]
        check("原稿级修订粒度：存在局部改动片段（非整段替换，w:ins/w:del）",
              bool(_lens) and min(_lens) <= 10, "%d 处痕迹，最短 %s 字" % (len(_lens), min(_lens) if _lens else "-"))
    except Exception as e:
        check("原稿级修订粒度自检", False, str(e))

    # --- 3. 内容自检 ---
    print("\n[3] 产出内容自检")
    try:
        import docx
        d = docx.Document(os.path.join(outdir, [f for f in produced if "审查意见报告" in f and "批注" not in f and f.endswith(".docx")][0]))
        body = "\n".join(p.text for p in d.paragraphs)
        check("报告含免责声明（报告段＋使用段全文）",
              "免责声明" in body and "现行有效" in body
              and "须人工复核" in body and "商业使用须作者书面授权" in body)
        check("报告含风险描述与法条", "风险描述" in body and "法律依据" in body)
    except Exception as e:
        check("报告内容自检", False, str(e))
    try:
        import zipfile
        p = os.path.join(outdir, [f for f in produced if "批注版" in f and f.endswith(".docx")][0])
        with zipfile.ZipFile(p) as z:
            xml = z.read("word/comments.xml").decode("utf-8", "ignore") if "word/comments.xml" in z.namelist() else ""
        check("批注版含 Word 批注（comments.xml）", xml.count("<w:comment ") >= 3, f"{xml.count('<w:comment ')} 条")
        # v3.36.0 意见四字段新顺序（评级→风险描述→修改建议→法律依据）＋评级星级红色
        _pos = [xml.find(k) for k in ("【评级】", "【风险描述】", "【修改建议】", "【法律依据】")]
        check("批注意见四字段按新顺序呈现（评级→风险描述→修改建议→法律依据）",
              all(x >= 0 for x in _pos) and _pos == sorted(_pos),
              "位置 " + ",".join(str(x) for x in _pos))
        check("批注评级星级红色（w:color FF0000 且含 ★）",
              "★" in xml and 'FF0000' in xml)
    except Exception as e:
        check("批注版内容自检", False, str(e))
    try:
        import openpyxl
        xf = os.path.join(outdir, [f for f in produced if f.endswith(".xlsx")][0])
        ws = openpyxl.load_workbook(xf).active
        check("Excel 含数据行", ws.max_row >= 3, f"{ws.max_row} 行")
    except Exception as e:
        check("Excel 内容自检", False, str(e))
    try:
        import docx as _dx2
        df = os.path.join(outdir, [f for f in produced if "文件比对报告" in f and f.endswith(".docx")][0])
        dd = _dx2.Document(df)
        dtext = "\n".join(p.text for p in dd.paragraphs) + "\n" + \
                "\n".join(c.text for t in dd.tables for r in t.rows for c in r.cells)
        check("文件比对报告含差异台账（变更类型 + 新增/修改行）",
              "变更类型" in dtext and ("新增" in dtext or "修改" in dtext))
    except Exception as e:
        check("文件比对报告内容自检", False, str(e))
    try:
        import docx as _dx
        mf = os.path.join(outdir, [f for f in produced if "原文脱敏版" in f and f.endswith(".docx")][0])
        mt = "\n".join(p.text for p in _dx.Document(mf).paragraphs)
        check("原文脱敏版已脱敏（手机号/姓名占位）", "13800138000" not in mt, "手机号已替换为占位符")
    except Exception as e:
        check("脱敏版内容自检", False, str(e))
    try:
        import docx as _dx3
        tf = os.path.join(outdir, [f for f in produced if "模板版" in f and f.endswith(".docx")][0])
        tt = "\n".join(p.text for p in _dx3.Document(tf).paragraphs)
        check("模板版含占位符说明表与占位符",
              "占位符说明表" in tt and "{{甲方全称}}" in tt and "模板正文" in tt)
        check("模板版含可选条款区与使用须知", "可选条款区" in tt and "使用须知" in tt)
        import zipfile as _zf3
        with _zf3.ZipFile(tf) as _z3:
            _c3 = (_z3.read("word/comments.xml").decode("utf-8")
                   if "word/comments.xml" in _z3.namelist() else "")
        check("模板版：标题说明批注 ＋ 可选条款批注（≥2 条）",
              _c3.count("<w:comment ") >= 2, "%d 条" % _c3.count("<w:comment "))
    except Exception as e:
        check("模板版内容自检", False, str(e))
    # --- 3.x 排版保真（B 档：样式档位 ＋ 段落角色推断，只对 1、3、4、6、7 生效） ---
    try:
        import docx as _dxf
        from docx.enum.text import WD_ALIGN_PARAGRAPH as _AL
        cf = os.path.join(outdir, [f for f in produced if "清洁版" in f and f.endswith(".docx")][0])
        ps = _dxf.Document(cf).paragraphs
        check("排版档位：清洁版文档标题居中", bool(ps) and ps[0].alignment == _AL.CENTER,
              (ps[0].text[:16] if ps else "无段落"))
        indented = [p for p in ps[2:] if p.text.strip() and p.paragraph_format.first_line_indent]
        check("排版档位：正文首行缩进 2 字符",
              any(p.paragraph_format.first_line_indent.pt >= 20 for p in indented),
              "%d 段已缩进" % len(indented))
        check("排版档位：行距 1.5 与段前距已套用",
              any(p.paragraph_format.line_spacing == 1.5 for p in ps)
              and any(p.paragraph_format.space_before for p in ps))
        rf = os.path.join(outdir, [f for f in produced if "审查意见报告" in f and "批注" not in f and f.endswith(".docx")][0])
        rps = _dxf.Document(rf).paragraphs
        check("排版档位：报告类不套样式档位（正文不缩进 / 行距未改，2、5、8、9、10）",
              bool(rps) and not any(p.paragraph_format.first_line_indent for p in rps)
              and not any(p.paragraph_format.line_spacing for p in rps))
        # 报告型五类标题居中：报告类不套样式档位，但标题对齐属报告固有版式（Title 样式默认左对齐，须显式居中）
        for _rp in ("审查意见批注版", "审查意见报告", "新旧比对", "文件比对报告", "模板版"):
            _cand = [f for f in produced if _rp in f and f.endswith(".docx")]
            if _rp == "审查意见报告":
                _cand = [f for f in _cand if "批注" not in f]
            if not _cand:
                check("报告型标题居中：%s" % _rp, False, "未见输出文件")
                continue
            _pp = _dxf.Document(os.path.join(outdir, _cand[0])).paragraphs
            check("报告型标题居中：%s" % _rp,
                  bool(_pp) and _pp[0].alignment == _AL.CENTER,
                  (_pp[0].text[:18] if _pp else "无段落"))
    except Exception as e:
        check("排版档位自检", False, str(e))

    # --- 3.z 交付物呈现口径（文档型不人为增加抬头；元数据进文档属性；3/6/7 零批注） ---
    print("\n[3.z] 交付物呈现口径（去抬头 · 文档属性 · 零批注）")
    # 本综合用例无 --source-docx：类型 1 已降级为 5 红线标记修订版，故以「红线标记修订版」入表
    # （slug 仅作标注，查找靠中文名）；修订版不入表（无原稿不产出，由 [2.x] 单独验证）。
    _DOC_KINDS = {"红线标记修订版": "redline", "清洁版": "clean",
                  "原文脱敏版": "masked", "原文照录版": "original"}
    _HEADER_MARKS = ["（修订模式）", "（红线格式）", "（清洁版）", "（原文脱敏版）", "（原文照录版）"]
    _ZERO_COMMENT = ["清洁版", "原文脱敏版", "原文照录版"]
    try:
        import zipfile as _zf
        for _zh in _DOC_KINDS:
            _f = [x for x in produced if _zh in x and "批注版" not in x and x.endswith(".docx")][0]
            with _zf.ZipFile(os.path.join(outdir, _f)) as _z:
                _xml = _z.read("word/document.xml").decode("utf-8")
                _core = _z.read("docProps/core.xml").decode("utf-8") if "docProps/core.xml" in _z.namelist() else ""
                _nc = (len(re.findall(r"<w:comment ", _z.read("word/comments.xml").decode("utf-8")))
                       if "word/comments.xml" in _z.namelist() else 0)
            _bad = [h for h in _HEADER_MARKS if h in _xml]
            check(f"文档型不人为增加抬头：{_zh}", not _bad,
                  "残留 " + "/".join(_bad) if _bad else "标题即原文标题、正文无说明段")
            check(f"类型/审查人/轮次已写入文档属性：{_zh}",
                  "cp:category" in _core and "SMOKE-TEST" in _core and "r1" in _core, _core[:0] or "core.xml")
            if _zh in _ZERO_COMMENT:
                check(f"对外/原文类零批注：{_zh}", _nc == 0, "%d 条批注（应为 0）" % _nc)
    except Exception as e:
        check("交付物呈现口径自检", False, str(e))

    # --- 3.y 半档 C（--source-docx：3、6、7 以原稿做底，版式沿用原稿） ---
    print("\n[3.y] 半档C 排版保真（--source-docx）")
    try:
        import docx as _dxc
        sd = os.path.join(sdir, "合同比对A版.docx")
        if not os.path.exists(sd):
            for n in ("半档C：make-docx 执行（--source-docx）",
                      "半档C：以原稿做底（段落数与原稿一致）",
                      "半档C：页边距沿用原稿"):
                skip(n, "无 A 版样本（自检样本缺失）")
        else:
            cout2 = os.path.join(work, "半档C")
            rc = run([PY, os.path.join(HERE, "make-docx.py"), spec,
                      "--reviewer", "SMOKE-TEST", "--types", "clean",
                      "--source-docx", sd, "--out", cout2])
            check("半档C：make-docx 执行（--source-docx）", rc.returncode == 0,
                  (rc.stderr or "")[-160:] if rc.returncode else "")
            fs = [f for f in os.listdir(cout2) if f.endswith(".docx")] if os.path.isdir(cout2) else []
            if not fs:
                check("半档C：产出清洁版", False, "未见输出文件")
            else:
                od = _dxc.Document(os.path.join(cout2, fs[0]))
                sd0 = _dxc.Document(sd)
                check("半档C：以原稿做底（段落数与原稿一致）",
                      len(od.paragraphs) == len(sd0.paragraphs),
                      "%d 段 vs 原稿 %d 段" % (len(od.paragraphs), len(sd0.paragraphs)))
                check("半档C：页边距沿用原稿（版式未重建）",
                      od.sections[0].left_margin == sd0.sections[0].left_margin,
                      str(od.sections[0].left_margin))
    except Exception as e:
        check("半档C 自检", False, str(e))

    # --- 3.z 原稿级修订（1 修订版 / 4 红线版：在原稿 run 之间插痕迹）---
    print("\n[3.z] 原稿级修订（1 修订版 / 4 红线版）")
    try:
        import docx as _dxr
        from docx.oxml.ns import qn as _qn
        sd = os.path.join(sdir, "合同比对A版.docx")
        if not os.path.exists(sd):
            for n in ("原稿修订：插入 w:ins/w:del 痕迹",
                      "原稿修订：接受全部修订＝改后文本",
                      "原稿修订：拒绝全部修订＝原文",
                      "原稿修订：红线版删除线/下划线并存",
                      "原稿修订：定位失败时降级并标注"):
                skip(n, "无 A 版样本（自检样本缺失）")
        else:
            _src = _dxr.Document(sd)
            _paras = [_p.text.strip() for _p in _src.paragraphs if _p.text.strip()]
            # 取「第一条 项目内容：…」整段做用例（标题＝首个分句，原文＝其后的正文）
            _whole = next((t for t in _paras if t.startswith("第一条")), _paras[-1])
            _head = _whole.split("：")[0] + "：" if "：" in _whole else _whole
            _orig = _whole[_whole.index("：") + 1:] if "：" in _whole else _whole
            _new = _orig.replace("四个阶段", "五个阶段") if "四个阶段" in _orig else _orig + "（已改）"
            rspec = {"name": "原稿修订自检", "source": "合同比对A版", "clauses": [
                {"heading": _head, "original": _orig, "revised": _new,
                 "comment": "自检用", "basis": "自检", "rating": "★"}]}
            rsp = os.path.join(work, "rev-spec.json")
            with open(rsp, "w", encoding="utf-8") as f:
                json.dump(rspec, f, ensure_ascii=False)
            rout = os.path.join(work, "原稿修订")
            rc = run([PY, os.path.join(HERE, "make-docx.py"), rsp,
                      "--reviewer", "SMOKE-TEST", "--types", "tracked,redline",
                      "--source-docx", sd, "--out", rout, "--ts", "20260101-0000"])
            check("原稿级修订：make-docx 执行", rc.returncode == 0,
                  (rc.stderr or "")[-160:] if rc.returncode else "")
            _fs = sorted(os.listdir(rout)) if os.path.isdir(rout) else []
            _tr = [f for f in _fs if "修订版" in f]
            _rl = [f for f in _fs if "红线" in f]

            def _acc(p):
                return "".join(t.text or "" for t in p._p.iter(_qn("w:t")))

            def _rej(p):
                out = []
                for el in p._p.iter():
                    if el.tag == _qn("w:t") and el.getparent().getparent().tag != _qn("w:ins"):
                        out.append(el.text or "")
                    elif el.tag == _qn("w:delText"):
                        out.append(el.text or "")
                return "".join(out)

            if not _tr:
                check("原稿修订：产出修订版", False, "未见修订版文件")
            else:
                d = _dxr.Document(os.path.join(rout, _tr[0]))
                ins = d.element.body.findall(".//" + _qn("w:ins"))
                dele = d.element.body.findall(".//" + _qn("w:del"))
                check("原稿修订：插入 w:ins/w:del 痕迹", bool(ins) and bool(dele),
                      "ins=%d del=%d" % (len(ins), len(dele)))
                _auth = {e.get(_qn("w:author")) for e in ins + dele}
                check("原稿修订：修订者＝审查人", _auth == {"SMOKE-TEST"}, str(_auth))
                _all = list(d.paragraphs)
                _hit = [p for p in _all if _new in _acc(p)]
                check("原稿修订：接受全部修订＝改后文本", bool(_hit),
                      (_acc(_hit[0])[:60] if _hit else "未找到改后文本"))
                _hit2 = [p for p in _all if _orig in _rej(p)]
                check("原稿修订：拒绝全部修订＝原文", bool(_hit2),
                      (_rej(_hit2[0])[:60] if _hit2 else "未找到原文"))
                check("原稿修订：版式沿用原稿（段落数不变）",
                      len(d.paragraphs) == len(_src.paragraphs),
                      "%d 段 vs 原稿 %d 段" % (len(d.paragraphs), len(_src.paragraphs)))
            if not _rl:
                check("原稿修订：产出红线版", False, "未见红线版文件")
            else:
                d2 = _dxr.Document(os.path.join(rout, _rl[0]))
                _st = [_r for p in d2.paragraphs for _r in p.runs if _r.font.strike]
                _ul = [_r for p in d2.paragraphs for _r in p.runs
                       if _r.font.underline and not _r.font.strike]
                check("原稿修订：红线版删除线/下划线并存", bool(_st) and bool(_ul),
                      "删除 %d 段／新增 %d 段" % (len(_st), len(_ul)))
            # 负向：给一条原稿里根本没有的条款 → 必须降级并标注，不得静默
            bspec = {"name": "原稿修订负向", "source": "合同比对A版", "clauses": [
                {"heading": "第九十九条 原稿根本不存在", "original": "原稿中并无此段文字内容",
                 "revised": "改后的内容"}]}
            bsp = os.path.join(work, "rev-bad.json")
            with open(bsp, "w", encoding="utf-8") as f:
                json.dump(bspec, f, ensure_ascii=False)
            bout = os.path.join(work, "原稿修订负向")
            run([PY, os.path.join(HERE, "make-docx.py"), bsp, "--reviewer", "SMOKE-TEST",
                 "--types", "tracked", "--source-docx", sd, "--out", bout,
                 "--ts", "20260101-0000"])
            _bf = [f for f in os.listdir(bout)] if os.path.isdir(bout) else []
            _deg = [f for f in _bf if "-准原稿B" in f]
            _cm = ""
            if _bf:
                try:
                    _cm = _dxr.Document(os.path.join(bout, _bf[0])).core_properties.comments or ""
                except Exception:
                    _cm = ""
            check("原稿修订：定位失败时降级并标注（文件名档位标记＋文档属性两处）",
                  bool(_deg) and "降级" in _cm,
                  "文件名档位标记=%s 属性含降级=%s" % (bool(_deg), "降级" in _cm))
    except Exception as e:
        check("原稿级修订自检", False, repr(e))

    # --- 3.z2 原稿就地批注（5 批注版：正文＝原稿、意见挂在原稿段落上）---
    # 这一组是 D-2 的回归守卫：v3.26.6 及以前 type 2 根本不读 --source-docx，
    # 交出的是「新建清单 ＋ 批注挂在清单标题上」，与 1 修订版行为不一致却看不出来。
    # 判据取**段落序列逐段相等**——只要它偷懒重建，段落数与文字必然不同，一眼红。
    print("\n[3.z2] 原稿就地批注（5 审查意见批注版）")
    _NC = ["批注版：以 --source-docx 为底（段落序列与原稿逐段相等）",
           "批注版：意见挂到原稿对应段落",
           "批注版：批注者＝审查人、条数＝实质意见数",
           "批注版：无原稿时回退并标注非原稿",
           "批注版：部分定位不到仍属原稿件（无档位标记、属性标注部分落位）",
           "批注版：.doc 老格式先转 .docx 再做底"]
    try:
        import docx as _dxn
        from docx.oxml.ns import qn as _qn2
        _sd = os.path.join(sdir, "合同比对A版.docx")
        if not os.path.exists(_sd):
            for _n in _NC:
                skip(_n, "无 A 版样本（自检样本缺失）")
        else:
            _src = _dxn.Document(_sd)
            _ptx = [p.text for p in _src.paragraphs]

            def _cl(i):
                """取第 i 段切出「标题＋正文」当一条审查意见（原文＝该段冒号后的整段）。"""
                head, _, body = _ptx[i].partition("：")
                return {"heading": head + "：", "original": body,
                        "revised": body + "（自检改写）", "rating": "★★",
                        "comment": "自检用", "basis": "自检用"}

            _si = [i for i, t in enumerate(_ptx) if t.startswith("第五条")][0]
            _cs = [_cl(_si), _cl(_si + 1)]
            _csp = os.path.join(work, "cmt-spec.json")
            with open(_csp, "w", encoding="utf-8") as f:
                json.dump({"name": "批注版自检", "source": "合同比对A版", "clauses": _cs},
                          f, ensure_ascii=False)

            def _run_cmt(spec_path, outdir, src=None, types="reportc"):
                cmd = [PY, os.path.join(HERE, "make-docx.py"), spec_path,
                       "--reviewer", "SMOKE-TEST", "--types", types,
                       "--out", outdir, "--ts", "20260101-0000"]
                if src:
                    cmd += ["--source-docx", src]
                run(cmd)
                fs = [x for x in os.listdir(outdir) if x.endswith(".docx")] if os.path.isdir(outdir) else []
                return fs

            _cout = os.path.join(work, "原稿批注")
            _fs = _run_cmt(_csp, _cout, _sd)
            if not _fs:
                for _n in _NC:
                    check(_n, False, "未见批注版产出")
            else:
                _f = _fs[0]
                _od = _dxn.Document(os.path.join(_cout, _f))
                _otx = [p.text for p in _od.paragraphs]
                check(_NC[0], _otx == _ptx,
                      "%d 段 vs 原稿 %d 段%s" % (len(_otx), len(_ptx),
                                                "" if _otx == _ptx else "（首处不同：%s ↔ %s）"
                                                % (next((a for a, b in zip(_otx, _ptx) if a != b), "")[:18],
                                                   next((b for a, b in zip(_otx, _ptx) if a != b), "")[:18])))
                # 批注锚点：必须落在原稿对应那一段上（不是新加的清单标题）
                _anch = [i for i, p in enumerate(_od.paragraphs)
                         if p._p.findall(".//" + _qn2("w:commentRangeStart"))]
                check(_NC[1], _anch == [_si, _si + 1],
                      "锚点段落 %s（应为 %s）" % (_anch, [_si, _si + 1]))
                import zipfile as _zfn
                with _zfn.ZipFile(os.path.join(_cout, _f)) as _z:
                    _cxml = (_z.read("word/comments.xml").decode("utf-8")
                             if "word/comments.xml" in _z.namelist() else "")
                _auth = set(re.findall(r'<w:comment [^>]*w:author="([^"]*)"', _cxml))
                check(_NC[2], len(re.findall(r"<w:comment ", _cxml)) == 2 and _auth == {"SMOKE-TEST"},
                      "%d 条，作者 %s" % (len(re.findall(r"<w:comment ", _cxml)), _auth))

                # 负向 1：不给原稿 → 必须回退「重建清单」并在文件名与正文同时标注，不得静默
                _dg = os.path.join(work, "批注无原稿")
                _df = _run_cmt(_csp, _dg)
                _dtx = "".join(p.text for p in _dxn.Document(os.path.join(_dg, _df[0])).paragraphs) if _df else ""
                check(_NC[3], bool(_df) and "-准原稿B" in _df[0] and "非原稿" in _dtx,
                      "%s｜正文标注=%s" % (_df[0] if _df else "无产出", "非原稿" in _dtx))

                # 负向 2：部分条款对不上 → 仍是原稿件（文件名无 -准原稿 标记），正文不作重建
                _psp = os.path.join(work, "cmt-part.json")
                with open(_psp, "w", encoding="utf-8") as f:
                    json.dump({"name": "批注版部分", "source": "合同比对A版",
                               "clauses": _cs + [{"heading": "第九十九条 原稿没有这一段",
                                                  "original": "原稿中并不存在这段文字",
                                                  "revised": "改后", "comment": "自检"}]},
                              f, ensure_ascii=False)
                _po = os.path.join(work, "批注部分落位")
                _pf = _run_cmt(_psp, _po, _sd)
                _ptx2 = ([p.text for p in _dxn.Document(os.path.join(_po, _pf[0])).paragraphs]
                         if _pf else [])
                import zipfile as _zfp
                _czmeta = ""
                if _pf:
                    with _zfp.ZipFile(os.path.join(_po, _pf[0])) as _zc:
                        _czmeta = _zc.read("docProps/core.xml").decode("utf-8", "replace")
                check(_NC[4], bool(_pf) and "-准原稿" not in _pf[0]
                          and "降级（部分）" in _czmeta and _ptx2 == _ptx,
                      "%s｜段落序列仍等于原稿=%s｜属性含部分落位=%s"
                      % (_pf[0] if _pf else "无产出", _ptx2 == _ptx, "降级（部分）" in _czmeta))

                # 正路 2：.doc 老格式——预读按文件头识别、转 .docx 后再做底
                _soc = shutil.which("soffice") or shutil.which("libreoffice")
                if not _soc:
                    skip(_NC[5], "本机无 LibreOffice：.doc 转换路径未验（缺它时技能降级并标注）")
                else:
                    _dd = os.path.join(work, "doc样本")
                    os.makedirs(_dd, exist_ok=True)
                    try:
                        run([_soc, "-env:UserInstallation=file://" + os.path.join(_dd, "lo-profile"),
                             "--headless", "--convert-to", "doc:MS Word 97", "--outdir", _dd, _sd],
                            timeout=300)
                    except Exception:
                        pass
                    _docf = os.path.join(_dd, os.path.splitext(os.path.basename(_sd))[0] + ".doc")
                    if not os.path.exists(_docf):
                        skip(_NC[5], "LibreOffice 未产出 .doc 样本，转换路径未验")
                    else:
                        _do = os.path.join(work, "批注-doc源")
                        _dff = _run_cmt(_csp, _do, _docf)
                        _dtx2 = ([p.text for p in _dxn.Document(os.path.join(_do, _dff[0])).paragraphs]
                                 if _dff else [])
                        check(_NC[5], _dtx2 == _ptx,
                              "%s｜段落序列与原稿一致=%s" % (_dff[0] if _dff else "无产出", _dtx2 == _ptx))
    except Exception as _e:
        check("原稿就地批注自检", False, repr(_e))

    # --- 3.4 法条核验（legal-verify.py ＋ core/legal-articles.json）---
    print("\n[3.4] 法条核验（离线原文库比对）")
    try:
        lv = os.path.join(HERE, "legal-verify.py")
        dbp = os.path.join(HERE, "..", "core", "legal-articles.json")
        check("法条核验：原文库可读且非空",
              os.path.exists(dbp) and os.path.getsize(dbp) > 20000,
              "%d 字节" % (os.path.getsize(dbp) if os.path.exists(dbp) else 0))
        if not os.path.exists(lv):
            check("法条核验：脚本存在", False, "缺 scripts/legal-verify.py")
        else:
            _ok = "《民法典》第五百八十五条规定，当事人可以约定一方违约时应当根据违约情况向对方支付一定数额的违约金。\n" \
                  "《劳动合同法》第四十六条规定，劳动者依照本法第三十八条规定解除劳动合同的，用人单位应当向劳动者支付经济补偿。\n"
            _okf = os.path.join(work, "lv-ok.md")
            with open(_okf, "w", encoding="utf-8") as f:
                f.write(_ok)
            r_ok = run([PY, lv, "--file", _okf])
            check("法条核验：正确引用判「通过」并退出 0",
                  r_ok.returncode == 0 and "通过" in (r_ok.stdout or ""),
                  head_lines(r_ok.stdout))
            # 负向一：编造的条号内容（585 条里没有「百分之三十」）
            _bad = "《民法典》第五百八十五条规定，违约金不得超过合同总价款的百分之三十。\n" \
                   "《民事诉讼法》第九百九十九条规定，当事人可以协议管辖。\n"
            _badf = os.path.join(work, "lv-bad.md")
            with open(_badf, "w", encoding="utf-8") as f:
                f.write(_bad)
            r_bad = run([PY, lv, "--file", _badf])
            check("法条核验：引述失真／条号不在库时判「待核验」并退出 1",
                  r_bad.returncode == 1 and "待核验" in (r_bad.stdout or ""),
                  head_lines(r_bad.stdout))
            # 负向二：版本提示（商标法 2027-01-01 起施行的新版条号整体前移）
            _ver = "《商标法》第四十三条规定，商标注册人可以通过签订商标使用许可合同，许可他人使用其注册商标。\n"
            _verf = os.path.join(work, "lv-ver.md")
            with open(_verf, "w", encoding="utf-8") as f:
                f.write(_ver)
            r_ver = run([PY, lv, "--file", _verf])
            check("法条核验：换代在即的法律给出「已修订／施行日」提示",
                  "修订" in (r_ver.stdout or "") and "2027-01-01" in (r_ver.stdout or ""),
                  head_lines(r_ver.stdout))
            # 机读输出
            _jf = os.path.join(work, "lv-out.json")
            run([PY, lv, "--file", _okf, "--json", _jf])
            _rows = []
            try:
                with open(_jf, encoding="utf-8") as f:
                    _rows = json.load(f).get("rows") or []
            except Exception:
                _rows = []
            check("法条核验：--json 产出机读结果（条号/判定/版本齐备）",
                  bool(_rows) and all({"law", "no", "status", "version"} <= set(r) for r in _rows),
                  "%d 行" % len(_rows))
            # 库规模与新增法：只**读库**不抓网，防止扩库后口径回退或法名识别漏配
            _dbj = {}
            try:
                with open(dbp, encoding="utf-8") as f:
                    _dbj = json.load(f)
            except Exception:
                _dbj = {}
            _nl = len(_dbj.get("laws") or {})
            _na = sum(len(v) for v in (_dbj.get("laws") or {}).values())
            check("法条核验：原文库规模达「多部法、覆盖面够用」",
                  _nl >= 15 and _na >= 300, "%d 部法、%d 条" % (_nl, _na))
            # 新增的合同／公司／数据合规四部法必须能被法名识别并核到条文
            _new = ("《公司法》第四十七条规定，全体股东认缴的出资额由股东按照公司章程的规定自公司成立之日起五年内缴足。\n"
                    "《数据安全法》第二十一条规定，国家建立数据分类分级保护制度。\n"
                    "《消费者权益保护法》第二十五条规定，经营者采用网络等方式销售商品，消费者有权自收到商品之日起七日内退货。\n")
            _newf = os.path.join(work, "lv-new.md")
            with open(_newf, "w", encoding="utf-8") as f:
                f.write(_new)
            r_new = run([PY, lv, "--file", _newf])
            check("法条核验：新增法（公司法／数据安全法／消保法）可识别并核到原文",
                  r_new.returncode == 0 and (r_new.stdout or "").count("通过") >= 3,
                  head_lines(r_new.stdout))

            # --- v3.26.5：三部新法 + 「之一」条 ---
            # 这三部是「规则正文引了、库里查不到」的那几部（发票条款、虚开发票两罪、
            # 药品广告），闭掉它们才算真能核。
            _three = ("《刑法》第二百零五条之一规定，虚开本法第二百零五条规定以外的其他发票，情节严重的，"
                      "处二年以下有期徒刑、拘役或者管制，并处罚金。\n"
                      "《药品管理法》第八十九条规定，药品广告应当经广告主所在地省、自治区、直辖市人民政府"
                      "确定的广告审查机关批准；未经批准的，不得发布。\n"
                      "《发票管理办法》第二十一条规定，开具发票应当按照规定的时限、顺序、栏目，"
                      "全部联次一次性如实开具。\n")
            _threef = os.path.join(work, "lv-three.md")
            with open(_threef, "w", encoding="utf-8") as f:
                f.write(_three)
            r_three = run([PY, lv, "--file", _threef])
            check("法条核验：新增三部（刑法／药品管理法／发票办法）可识别并核到原文",
                  r_three.returncode == 0 and (r_three.stdout or "").count("通过") >= 3,
                  head_lines(r_three.stdout))
            # 增设条必须与主条分开存：合并即「两个罪名一条文」，且查得到 205、
            # 查不到 205 之一而看不出少了（v3.26.5 修的就是这个）
            _xj = (_dbj.get("laws") or {}).get("刑法") or {}
            check("法规库：增设条独立成条（205 与 205.1 并存）",
                  "205" in _xj and "205.1" in _xj,
                  "刑法条号：%s" % ",".join(sorted(_xj, key=lambda k: float(k))))
            # 版本关：1997 年原文第 205 条含「处无期徒刑或者死刑」，
            # 该档已由修正案八（2011-05-01）删除。库里若还有，就是把废条文当真值源。
            _t205 = (_xj.get("205") or {}).get("text") or "未收录"
            check("法规库：刑法 205 为现行文本（不含修正案八已删的死刑档）",
                  _t205 != "未收录" and "死刑" not in _t205, _t205[:40])
            # 检索侧：条号标签要把「之一」放在「条」后（第205条之一），写成
            # 「第205 之一条」既不成话、也会让条号解析匹配不到
            r_one = run([PY, os.path.join(HERE, "legal-search.py"),
                         "--article", "刑法", "205之一"])
            check("法规检索：按「205之一」精确命中增设条",
                  r_one.returncode == 0 and "第205条之一" in (r_one.stdout or ""),
                  head_lines(r_one.stdout))

            # --- v3.26.11（H-08）：「待核验」拆成因 ---
            # 病征不是「判错了」，而是**判对了却读不懂**：判词只有「待核验」三个字时，
            # 使用者一律读成「库里没这条」，于是把「条号旧了」记成「库缺条」，信任被自己的工具消耗掉。
            # 判据三样：①映射解析得出（防「注记写着、核验不输出」）②四种成因各自可辨 ③不许一刀切误伤。
            def _row1(out):
                return [l for l in (out or "").splitlines() if l.startswith("| 1 |")]

            import importlib.util as _ilu8
            _sp8 = _ilu8.spec_from_file_location("_lv8", lv)
            _m8 = _ilu8.module_from_spec(_sp8)
            _sp8.loader.exec_module(_m8)
            _omap = {k: _m8.old_new_map(((_dbj.get("meta") or {}).get(k) or {}).get("note"))
                     for k in ("发票管理办法", "反不正当竞争法")}
            check("法条核验：旧条号映射能从版本注记里解析出来（防「注记写着、核验不输出」）",
                  _omap.get("发票管理办法", {}).get(22) == 21
                  and _omap.get("反不正当竞争法", {}).get(7) == 8,
                  "发票 %s；反不正当竞争 %s" % (_omap.get("发票管理办法"), _omap.get("反不正当竞争法")))

            _case8 = [
                ("lv-shift1.md", "《发票管理办法》第二十二条规定，任何单位和个人不得虚开发票。\n",
                 "条号疑旧", "第21条",
                 "引 2019 版旧条号 → 判「条号疑旧」并直接给出「旧22→新21」"),
                ("lv-shift2.md", "《反不正当竞争法》第七条规定，经营者不得采用财物或者其他手段贿赂交易相对方的工作人员。\n",
                 "条号疑旧", "第8条",
                 "另一部法的旧条号同样识别（旧7→新8）——不能只认一部法"),
                ("lv-outside.md", "《食品安全法》第一百条规定，食品生产经营者应当建立食品安全追溯体系。\n",
                 "库外未收录", "",
                 "真库外条号判「库外未收录」，不得与「条号疑旧」混为一谈"),
                ("lv-summ.md", "《刑法》第二百零五条规定，虚开增值税专用发票的，构成虚开增值税专用发票罪。\n",
                 "表述偏差", "",
                 "罪名式概括判「表述偏差」——大意是对的，说成「引述失真」会冤枉人"),
            ]
            for _fn, _txt, _cause, _extra, _name in _case8:
                _fp = os.path.join(work, _fn)
                with open(_fp, "w", encoding="utf-8") as f:
                    f.write(_txt)
                _r = run([PY, lv, "--file", _fp])
                _r1 = _row1(_r.stdout)
                # 成因在「判定」列（表格行里查），改写后的新条号在「逐条说明」里（全文查）——
                # 两处分开放，是因为判据要钉的正是「判定与解释都得对」，只对一半也算没过。
                check("法条核验：" + _name,
                      bool(_r1) and _cause in _r1[0] and (_extra in (_r.stdout or "") if _extra else True),
                      _r1[0][:130] if _r1 else head_lines(_r.stdout))
            # 反向：改引现条号后必须判「通过」，且判定列**不带成因后缀**
            # （只要带了，就说明判据是一刀切挂上去的，不是按成因给的）
            _nowf = os.path.join(work, "lv-now.md")
            with open(_nowf, "w", encoding="utf-8") as f:
                f.write("《发票管理办法》第二十一条规定，开具发票应当按照规定的时限、顺序、栏目，"
                        "全部联次一次性如实开具。\n")
            _r_nw = run([PY, lv, "--file", _nowf])
            _r1nw = _row1(_r_nw.stdout)
            check("法条核验：改引现条号后判「通过」，判定列不带成因后缀（不许一刀切）",
                  bool(_r1nw) and "通过" in _r1nw[0] and "·" not in _r1nw[0].split("|")[4],
                  _r1nw[0][:130] if _r1nw else head_lines(_r_nw.stdout))
    except Exception as e:
        check("法条核验自检", False, repr(e))

    # --- 3.45 模板引擎（占位符必填／条件段／版本留痕）---
    print("\n[3.45] 模板引擎（模板版出件前的硬闸）")
    try:
        te = os.path.join(HERE, "tpl-engine.py")
        if not os.path.exists(te):
            check("模板引擎：脚本存在", False, "缺 scripts/tpl-engine.py")
        else:
            check("模板引擎：脚本存在", True, "scripts/tpl-engine.py")

            def _tpl(body, values=None, sw=None, meta=None, placeholders=None):
                t = {"name": "T（模板）", "body": body,
                     "placeholders": placeholders if placeholders is not None else
                     [{"name": "{{甲方全称}}", "meaning": "x", "required": True}],
                     "values": values if values is not None else {"甲方全称": "某公司"}}
                if sw is not None:
                    t["switches"] = sw
                if meta is not None:
                    t["meta"] = meta
                return {"name": "T", "template": t}

            HDR = "<!-- tpl: T | ver: 1.0.0 | date: 2026-01-01 | 变更: 初版 -->\n"
            # ① 体检模式：结构对就过（不看必填填没填）
            p_ok = os.path.join(work, "tpl-ok.json")
            json.dump(_tpl(HDR + "甲方：{{甲方全称}}\n{{#有担保}}\n担保。\n{{/有担保}}\n"
                           "{{^有担保}}\n无担保。\n{{/有担保}}", sw={"有担保": True}),
                      open(p_ok, "w", encoding="utf-8"), ensure_ascii=False)
            r1 = run([PY, te, "check", p_ok])
            check("模板引擎：结构合规的模板体检通过",
                  r1.returncode == 0 and "版本 1.0.0" in (r1.stdout or ""), head_lines(r1.stdout))

            # ② 出件模式：必填未填要拦
            p_blank = os.path.join(work, "tpl-blank.json")
            json.dump(_tpl(HDR + "甲方：{{甲方全称}}", values={}, sw={}),
                      open(p_blank, "w", encoding="utf-8"), ensure_ascii=False)
            r2 = run([PY, te, "render", p_blank])
            check("模板引擎：必填占位符未填实即拦下（退出 1）",
                  r2.returncode == 1 and "必填占位符未填实" in (r2.stdout or ""),
                  head_lines(r2.stdout))

            # ③ 条件段按开关取舍：开=留、关=删
            p_sw = os.path.join(work, "tpl-sw.json")
            json.dump(_tpl(HDR + "前段。\n{{#有担保}}\n担保条款。\n{{/有担保}}\n后段。"),
                      open(p_sw, "w", encoding="utf-8"), ensure_ascii=False)
            o_on = run([PY, te, "render", p_sw, "--switch", "有担保=1"])
            o_off = run([PY, te, "render", p_sw, "--switch", "有担保=0"])
            check("模板引擎：条件段按开关取舍（开则留、关则删）",
                  "担保条款" in (o_on.stdout or "") and "担保条款" not in (o_off.stdout or ""),
                  "开=%s／关=%s" % ("留" if "担保条款" in (o_on.stdout or "") else "删",
                                   "留" if "担保条款" in (o_off.stdout or "") else "删"))

            # ④ 开关未给值不得默认保留（默认保留＝偷偷加条款）
            r4 = run([PY, te, "render", p_sw])
            check("模板引擎：条件段开关未给值即拦下（不默认保留）",
                  r4.returncode == 1 and "开关未给值" in (r4.stdout or ""),
                  head_lines(r4.stdout))

            # ⑤ 版本留痕缺失要拦；版本号写得出
            p_nover = os.path.join(work, "tpl-nover.json")
            json.dump(_tpl("甲方：{{甲方全称}}"), open(p_nover, "w", encoding="utf-8"),
                      ensure_ascii=False)
            r5 = run([PY, te, "check", p_nover])
            check("模板引擎：缺版本留痕即拦下（模板改了没法追溯）",
                  r5.returncode == 1 and "版本留痕" in (r5.stdout or ""), head_lines(r5.stdout))

            # ⑥ make-docx 出模板版：版本号进文档属性与正文
            p_full = os.path.join(work, "tpl-full.json")
            json.dump(_tpl(HDR + "甲方：{{甲方全称}}", sw={}), open(p_full, "w", encoding="utf-8"),
                      ensure_ascii=False)
            outd = os.path.join(work, "tpl-out")
            r6 = run([PY, os.path.join(HERE, "make-docx.py"), p_full, "--types", "template",
                      "--reviewer", "冒烟测试", "--out", outd, "--ts", "20260101-0000"])
            got = ""
            try:
                from docx import Document as _Doc
                fns = [f for f in os.listdir(outd) if f.endswith(".docx")]
                if fns:
                    _d = _Doc(os.path.join(outd, fns[0]))
                    got = (_d.core_properties.subject or "") + "".join(p.text for p in _d.paragraphs)
            except Exception:
                pass
            check("模板引擎：模板版出件把版本号写进文档属性与正文",
                  r6.returncode == 0 and "1.0.0" in got, "版本串%s在产出中" % ("" if "1.0.0" in got else "不"))

            # ⑦ 出件闸生效：必填未填时 make-docx 必须拒绝出件
            r7 = run([PY, os.path.join(HERE, "make-docx.py"), p_blank, "--types", "template",
                      "--reviewer", "冒烟测试", "--out", os.path.join(work, "tpl-out2"),
                      "--ts", "20260101-0000"])
            check("模板引擎：模板不合规时 make-docx 拒绝出件（拦得住）",
                  r7.returncode != 0 and "校验未通过" in ((r7.stdout or "") + (r7.stderr or "")),
                  head_lines(r7.stdout))
    except Exception as e:
        check("模板引擎自检", False, repr(e))

    # --- 3.47 核验引擎（产物出得去出不去的裁判）---
    print("\n[3.47] 核验引擎（四类核验／三档出口）")
    try:
        vf = os.path.join(HERE, "verify.py")
        if not os.path.exists(vf):
            check("核验引擎：脚本存在", False, "缺 scripts/verify.py")
        else:
            check("核验引擎：脚本存在", True, "scripts/verify.py")

            # ① 干净文本必须判「通过」（不许误伤）
            p_ok = os.path.join(work, "vf-ok.md")
            open(p_ok, "w", encoding="utf-8").write(
                "第一条 甲方应于2025年3月1日前交货。\n"
                "第二条 货款人民币12,000元（大写：壹万贰仟元整）。\n"
                "第三条 未尽事宜依照第一条办理。\n")
            r1 = run([PY, vf, "--file", p_ok, "--only", "caliber"])
            check("核验引擎：干净文本判通过（不误伤）",
                  r1.returncode == 0 and "通过" in (r1.stdout or ""), head_lines(r1.stdout))

            # ② 四类机械错误各拦一次，且必须给定位
            p_bad = os.path.join(work, "vf-bad.md")
            open(p_bad, "w", encoding="utf-8").write(
                "第一条 甲方：{{甲方全称}}。\n"
                "第二条 自2025年3月1日至2025年1月1日止。\n"
                "第三条 货款人民币12,000元（大写：壹拾贰万元整）。\n"
                "第四条 依照第九条办理。\n")
            r2 = run([PY, vf, "--file", p_bad, "--only", "caliber"])
            o2 = r2.stdout or ""
            check("核验引擎：占位符残留／日期倒置／金额大小写不一致 三类拦下（退出 1）",
                  r2.returncode == 1 and "占位符" in o2 and "日期区间倒置" in o2
                  and "金额大小写" in o2, head_lines(o2))
            check("核验引擎：每个问题都给定位（不给定位于使用者无用）",
                  "第 1 行" in o2 and "第 2 行" in o2 and "第 3 行" in o2,
                  "定位出现 %d 次" % o2.count("第 "))

            # ③ 机器可读：--json 落盘且结构完整
            p_json = os.path.join(work, "vf.json")
            r3 = run([PY, vf, "--file", p_bad, "--only", "caliber", "--json", p_json])
            ok_json, why = False, "未生成"
            try:
                d = json.load(open(p_json, encoding="utf-8"))
                fs = d.get("findings") or []
                ok_json = (d.get("level") == "拦下" and fs
                           and all(f.get("loc") for f in fs if f.get("level") != "通过"))
                why = "level=%s／%d 项" % (d.get("level"), len(fs))
            except Exception as e:
                why = repr(e)
            check("核验引擎：--json 输出机读结果且复核项均带定位", ok_json, why)

            # ④ 金额大小写按钱数比、不按字形比（合法异写不得误报）
            p_amt = os.path.join(work, "vf-amt.md")
            open(p_amt, "w", encoding="utf-8").write(
                "第一条 货款人民币100,000元（大写：拾万元整）。\n"
                "第二条 货款人民币12,000元（大写：壹万贰仟圆整）。\n"
                "第三条 货款人民币12,000.05元（大写：壹万贰仟元零伍分）。\n")
            r4 = run([PY, vf, "--file", p_amt, "--only", "caliber"])
            check("核验引擎：大写合法异写不误报（拾万＝壹拾万／圆＝元／零伍分）",
                  r4.returncode == 0, head_lines(r4.stdout))
    except Exception as e:
        check("核验引擎自检", False, repr(e))

    # --- 3.48 失衡画像（单文档内部多处问题的横向归纳）---
    print("\n[3.48] 失衡画像（横向归纳）")
    try:
        im = os.path.join(HERE, "imbalance.py")
        if not os.path.exists(im):
            check("失衡画像：脚本存在", False, "缺 scripts/imbalance.py")
        else:
            check("失衡画像：脚本存在", True, "scripts/imbalance.py")
            r1 = run([PY, im, "--self-test"])
            check("失衡画像：内置判定用例全过",
                  r1.returncode == 0 and "自检通过" in (r1.stdout or ""), head_lines(r1.stdout))

            # 真跑一组：11 条计入、9 条不利 → 系统性偏移，且只列真正集中的维度
            p_rows = os.path.join(work, "imb-rows.json")
            rows = [{"no": "8.%d" % i, "level": "★★", "dim": "违约责任", "against": True}
                    for i in range(1, 5)]
            rows += [{"no": "4.%d" % i, "level": "★★", "dim": "付款与结算", "against": True}
                     for i in range(1, 4)]
            rows += [{"no": "3.2", "level": "★★", "dim": "交付与验收", "against": True},
                     {"no": "12.1", "level": "★★", "dim": "管辖与争议解决", "against": True},
                     {"no": "6.5", "level": "★★", "dim": "解除与终止", "against": False},
                     {"no": "2.1", "level": "★", "dim": "交付与验收", "against": True}]
            json.dump(rows, open(p_rows, "w", encoding="utf-8"), ensure_ascii=False)
            r2 = run([PY, im, "--rows", p_rows, "--side", "甲方"])
            o2 = r2.stdout or ""
            check("失衡画像：同向占多数即判系统性偏移，并给出证据计数",
                  r2.returncode == 0 and "系统性有利于对方" in o2
                  and "计入 10 条" in o2 and "占 90%" in o2, head_lines(o2))
            check("失衡画像：★ 提示项不参与统计",
                  "已剔除 1 条 ★" in o2, head_lines(o2))
            check("失衡画像：最集中维度不把只有 1 条的维度算进去",
                  "最集中维度：违约责任、付款与结算" in o2, head_lines(o2))

            # 样本不足必须不判（宁可交诚实结论，不硬凑洞察）
            p_empty = os.path.join(work, "imb-empty.json")
            json.dump([{"no": "1", "level": "★★", "dim": "违约责任", "against": True},
                       {"no": "2", "level": "★★", "dim": "违约责任", "against": True}],
                      open(p_empty, "w", encoding="utf-8"), ensure_ascii=False)
            r3 = run([PY, im, "--rows", p_empty, "--side", "甲方"])
            check("失衡画像：样本不足 3 条时明说不判（不硬凑系统性结论）",
                  r3.returncode == 0 and "未发现系统性偏移" in (r3.stdout or "")
                  and "不足 3 条" in (r3.stdout or ""), head_lines(r3.stdout))

            # 没立场 → 不许给偏向结论，也不许印百分比（数字会被直接抄走）
            r4 = run([PY, im, "--rows", p_rows])
            o4 = r4.stdout or ""
            check("失衡画像：未指定立场时不给偏向结论，也不印百分比",
                  r4.returncode == 0 and "不做偏向判断" in o4
                  and "占 " not in o4 and "维度分布" not in o4, head_lines(o4))

            # 坏数据必须报错退出，不能静默给一份假结论
            p_badrows = os.path.join(work, "imb-bad.json")
            open(p_badrows, "w", encoding="utf-8").write('{"a": 1}')
            r5 = run([PY, im, "--rows", p_badrows, "--side", "甲方"])
            check("失衡画像：数据格式不对时报错退出（不静默给假结论）",
                  r5.returncode == 2, tail_line(r5.stdout))
    except Exception as e:
        check("失衡画像自检", False, repr(e))

    # --- 3.49 法规库失效巡检（引擎 13：库与已登记源是否仍一致）---
    print("\n[3.49] 法规库失效巡检（离线自检，不联网）")
    try:
        fp = os.path.join(HERE, "freshness-patrol.py")
        if not os.path.exists(fp):
            check("法规库失效巡检：脚本存在", False, "缺 scripts/freshness-patrol.py")
        else:
            check("法规库失效巡检：脚本存在", True, "scripts/freshness-patrol.py")
            r = run([PY, fp, "--self-test"])
            o = r.stdout or ""
            check("法规库失效巡检：离线自检全过（判据可分辨一致/换版，库内源可定位）",
                  r.returncode == 0
                  and "同一条文必判一致" in o
                  and "混入条目标题须判不一致" in o
                  and "库内 sources 均带 grp/enc" in o,
                  head_lines(o))
    except Exception as e:
        check("法规库失效巡检自检", False, repr(e))

    # --- 3.50 法规库交叉验证（引擎 14：库内条文多源比对是否可信）---
    print("\n[3.50] 法规库交叉验证（多源比对算法 + 库内置信）")
    try:
        xc = os.path.join(HERE, "legal-crosscheck.py")
        if not os.path.exists(xc):
            check("法规库交叉验证：模块存在", False, "缺 scripts/legal-crosscheck.py")
        else:
            check("法规库交叉验证：模块存在", True, "scripts/legal-crosscheck.py")
            import importlib.util as _ilu
            _sp = _ilu.spec_from_file_location("_xc_probe", xc)
            _xm = _ilu.module_from_spec(_sp)
            _sp.loader.exec_module(_xm)
            a_same = "用人单位自用工之日起即与劳动者建立劳动关系。"
            a_diff = "经营者不得实施下列混淆行为，引人误认为是他人商品。"
            v_same = _xm.verdict([("A", a_same), ("B", a_same)])
            v_diff = _xm.verdict([("A", a_same), ("B", a_diff)])
            v_single = _xm.verdict([("A", a_same)])
            check("法规库交叉验证：两源全等判 multi-ok（已核）",
                  v_same["status"] == "multi-ok" and v_same["verified"] is True, str(v_same))
            check("法规库交叉验证：两源明显不同判 conflict（不猜谁对）",
                  v_diff["status"] == "conflict", str(v_diff))
            check("法规库交叉验证：单源判 single、verified=False（绝不伪装已核）",
                  v_single["status"] == "single" and v_single["verified"] is False, str(v_single))
            # 库内置信：下钻到条文层，凡有 status 字段者不得瞒报 single/conflict
            dbp = os.path.join(os.path.dirname(HERE), "core", "legal-articles.json")
            db = json.load(open(dbp, encoding="utf-8"))
            arts = []
            for _lw, _val in (db.get("laws") or {}).items():
                if isinstance(_val, dict):
                    arts.extend(_val.values())
                elif isinstance(_val, list):
                    arts.extend(_val)
            bad = [a.get("status") for a in arts
                   if isinstance(a, dict) and a.get("status") not in ("multi-ok", None)]
            check("法规库交叉验证：库内条文状态可信（无 single/conflict 瞒报）",
                  not bad, "异常状态: %s" % bad[:5])
    except Exception as e:
        check("法规库交叉验证自检", False, repr(e))

    # --- 3.51 法规检索引擎（引擎 16：检索 + 要件呈现，红线是「不下结论」）---
    print("\n[3.51] 法规检索引擎（要件呈现 + 红线：不下结论）")
    try:
        lp = os.path.join(HERE, "legal-search.py")
        if not os.path.exists(lp):
            check("法规检索：脚本存在", False, "缺 scripts/legal-search.py")
        else:
            check("法规检索：脚本存在", True, "scripts/legal-search.py")

            # (a) 精确条号命中，且要件是原文片段
            r = run([PY, lp, "--article", "民法典", "585"])
            o = r.stdout or ""
            check("法规检索：精确条号命中并给出原文",
                  r.returncode == 0 and "第五百八十五条" not in o and "违约金" in o,
                  head_lines(o))
            check("法规检索：要件逐条列出（非空即说明抽取生效）",
                  "适用要件" in o or "无可机械拆解" in o, head_lines(o))

            # (b) 未命中必须明说「未收录」，退出码 1
            r2 = run([PY, lp, "--article", "民法典", "99999"])
            o2 = r2.stdout or ""
            check("法规检索：库外条号明说未收录、不猜（退出码 1）",
                  r2.returncode == 1 and "未收录" in o2 and "不凭记忆" in o2,
                  head_lines(o2))

            # (c) 覆盖面必须自报（防止被当成法律全集）
            r3 = run([PY, lp, "--coverage"])
            o3 = r3.stdout or ""
            check("法规检索：主动报覆盖面（非法律全集）",
                  r3.returncode == 0 and "不是法律全集" in o3, head_lines(o3))

            # (d) 红线：脚本生成部分不得出现结论性用语
            #     法条原文里的「构成违约」是法条自己的话，须先剔除再扫
            import importlib.util as _ilu2
            _sp = _ilu2.spec_from_file_location("_ls_probe", lp)
            _ls = _ilu2.module_from_spec(_sp)
            _sp.loader.exec_module(_ls)
            _db = _ls.load_db()
            BANNED = ["建议你", "你应当", "你可以主张", "胜诉", "败诉", "胜算",
                      "本案应", "你有权要求", "结论是", "因此你", "判令", "法院会"]
            dirty = []
            for _q in ["竞业限制期限", "违约金", "个人信息处理", "格式条款",
                       "劳动合同解除", "担保"]:
                _res = _ls.search_in_db(_q, _db, limit=5)
                if not _res:
                    continue
                _md = _ls.render(_res, _q, _db)
                _scrub = _md
                for _r in _res:
                    _scrub = _scrub.replace(_r["text"], "")
                    _rq = _ls.split_requirements(_r["text"])
                    for _x in [_rq["scene"]] + _rq["reqs"] + _rq["excepts"]:
                        if _x:
                            _scrub = _scrub.replace(_x, "")
                _hit = [w for w in BANNED if w in _scrub]
                if _hit:
                    dirty.append((_q, _hit))
            check("法规检索：脚本生成部分无结论性用语（只讲要件不下结论）",
                  not dirty, "越界: %s" % dirty[:3])

            # (e) 条款反查：给候选 ＋ 命中术语，且必须自陈「不作适用判断」
            rc = run([PY, lp, "--from-clause",
                      "乙方逾期付款的，每逾期一日按应付未付金额的万分之五支付违约金"])
            oc = rc.stdout or ""
            check("条款反查：出候选并列出命中术语（可核验，不是黑箱打分）",
                  rc.returncode == 0 and "命中术语" in oc and "不是法律适用结论" in oc,
                  head_lines(oc))
            check("条款反查：自陈不作适用判断（相关度≠该条就管这件事）",
                  "不说明该条就管这件事" in oc, head_lines(oc))

            # (f) 多法对照：必须按法分组，且不得比较优劣
            rx = run([PY, lp, "--ask", "违约金", "--cross"])
            ox = rx.stdout or ""
            check("多法对照：按法分组横向列出，且自陈不判该适用哪一部",
                  rx.returncode == 0 and "多法对照" in ox and "不判断该适用哪一部" in ox,
                  head_lines(ox))

            # (g) 库外必须给检索单——「没查到」不能就这么完了
            rs = run([PY, lp, "--article", "民法典", "9999"])
            oq = rs.stdout or ""
            check("库外检索单：查不到时给出下一步去处（不把没查到说成没问题）",
                  rs.returncode == 1 and "库外检索单" in oq and "法律与案例检索助手" in oq,
                  head_lines(oq))
    except Exception as e:
        check("法规检索引擎自检", False, repr(e))

    # --- 3.52 结构化引擎（引擎 3：字段树 + 原文锚点）---
    print("\n[3.52] 结构化引擎（字段树 + 原文锚点）")
    try:
        sp2 = os.path.join(HERE, "structure.py")
        if not os.path.exists(sp2):
            check("结构化：脚本存在", False, "缺 scripts/structure.py")
        else:
            check("结构化：脚本存在", True, "scripts/structure.py")
            sample = ("甲方：北京某某科技有限公司\n乙方：上海某某贸易有限公司\n"
                      "第二条 标的：服务器设备一批\n"
                      "第三条 甲方应于2026年1月1日前支付货款100万元。\n"
                      "第四条 乙方应于收到货款后30日内交付。\n"
                      "第五条 违约责任：按合同总价20%支付违约金。\n"
                      "第六条 其他事项另行约定。")
            r = run([PY, sp2, "--text", sample])
            o = r.stdout or ""
            check("结构化：当事人/金额/日期/期限/标的均抽出",
                  r.returncode == 0 and "北京某某科技有限公司" in o
                  and "100万元" in o and "2026年1月1日" in o
                  and "30日内" in o and "服务器设备一批" in o, head_lines(o))
            check("结构化：比例型金额单独识别（合同总价20%）",
                  "比例金额" in o and "合同总价20%" in o, head_lines(o))
            check("结构化：「另行约定」标为另约而非漏抽",
                  "另约" in o, head_lines(o))
            check("结构化：每个取值都带原文锚点",
                  o.count("…") >= 6, "锚点数 %d" % o.count("…"))
            # 抽不到必须明说未识别，不许编
            r2 = run([PY, sp2, "--text", "本合同未尽事宜由双方协商解决。"])
            o2 = r2.stdout or ""
            check("结构化：抽不到即标「未识别」，不猜测",
                  "未识别" in o2 and "不猜测" in o2, head_lines(o2))
    except Exception as e:
        check("结构化引擎自检", False, repr(e))

    # --- 3.53 公文格式引擎（引擎 10：GB/T 9704 体检）---
    print("\n[3.53] 公文格式引擎（GB/T 9704 体检）")
    try:
        gp = os.path.join(HERE, "gb9704.py")
        if not os.path.exists(gp):
            check("公文格式：脚本存在", False, "缺 scripts/gb9704.py")
        else:
            check("公文格式：脚本存在", True, "scripts/gb9704.py")
            r = run([PY, gp, "--rules"])
            o = r.stdout or ""
            check("公文格式：覆盖项清单可读，且标注可机测与否",
                  r.returncode == 0 and "可机器判定" in o and "否" in o, head_lines(o))

            # 造两份 docx：一份合标、一份故意不合规，验证判据方向不反
            try:
                from docx import Document
                from docx.shared import Pt, Mm
                from docx.enum.text import WD_ALIGN_PARAGRAPH
                import tempfile as _tf
                _td = _tf.mkdtemp(prefix="gb9704-")
                good = os.path.join(_td, "good.docx")
                d = Document()
                s = d.sections[0]
                s.page_width, s.page_height = Mm(210), Mm(297)
                s.top_margin, s.bottom_margin = Mm(37), Mm(35)
                s.left_margin, s.right_margin = Mm(28), Mm(26)
                p = d.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.add_run("关于开展检查工作的通知").font.size = Pt(22)
                p2 = d.add_paragraph()
                p2.add_run("各单位应于本月底前完成自查。").font.size = Pt(16)
                d.save(good)

                bad = os.path.join(_td, "bad.docx")
                d2 = Document()
                s2 = d2.sections[0]
                s2.top_margin, s2.left_margin = Mm(25), Mm(20)
                p3 = d2.add_paragraph()
                p3.add_run("标题").font.size = Pt(14)
                d2.save(bad)

                rg = run([PY, gp, "--check", good])
                rb = run([PY, gp, "--check", bad])
                check("公文格式：合标件判通过（退出码 0）",
                      rg.returncode == 0 and "不符合 0 项" in (rg.stdout or ""),
                      head_lines(rg.stdout))
                check("公文格式：不合规件报不符合并给偏差值（退出码 1）",
                      rb.returncode == 1 and "差" in (rb.stdout or "")
                      and "不符合" in (rb.stdout or ""), head_lines(rb.stdout))
                check("公文格式：算不出的项明标「需人工」，不冒充机测",
                      "需人工" in (rg.stdout or ""), head_lines(rg.stdout))

                # —— 可归档报告（--report）：留档件必须能自证「检的是哪一份」——
                _rm = os.path.join(_td, "rpt.md")
                _r1 = run([PY, gp, "--check", bad, "--report", _rm])
                _mt = ""
                if os.path.exists(_rm):
                    with open(_rm, encoding="utf-8") as _f:
                        _mt = _f.read()
                check("公文报告：MD 出件含「国标要求／实测／偏差」三列与受检文件摘要",
                      _r1.returncode == 1 and all(
                          k in _mt for k in ("国标要求", "实测", "偏差", "SHA-256")),
                      head_lines(_mt))
                # 摘要必须是**现算**的：写死一个值、或从别处串来的值，都会在这条上露馅。
                import hashlib as _hl
                with open(bad, "rb") as _bf:
                    _real = _hl.sha256(_bf.read()).hexdigest()
                # 详情写成两种结果都说得通的话：冒烟日志里 PASS 也会打印 detail，
                # 若写「未出现在报告中」，通过的那次反而像失败了。
                check("公文报告：SHA-256 与受检文件实算一致（写死或串源会被逮住）",
                      _real in _mt,
                      "实算 %s…（%s报告内）"
                      % (_real[:16], "见" if _real in _mt else "不在"))
                check("公文报告：结论自带效力边界（0 项不符合 ≠ 版式已合标）",
                      "不能视为版式已合标" in _mt,
                      "结论段%s「需人工项未核前不能视为合标」"
                      % ("含" if "不能视为版式已合标" in _mt else "缺"))

                _rd = os.path.join(_td, "rpt.docx")
                _r2 = run([PY, gp, "--check", bad, "--report", _rd])
                _tbls, _wtext = 0, ""
                if os.path.exists(_rd):
                    from docx import Document as _Doc2
                    _dd = _Doc2(_rd)
                    _tbls = len(_dd.tables)
                    _wtext = "\n".join(p.text for p in _dd.paragraphs) + "".join(
                        c.text for t in _dd.tables for row in t.rows for c in row.cells)
                check("公文报告：Word 出件可读回，含受检信息表与逐项比对表",
                      _r2.returncode == 1 and _tbls == 2, "表格数 %d" % _tbls)
                # emoji 在本机能显示、在别人机器上常缺字形渲染成方框——归档件不能赌
                # 收件人装了什么字体，故结论列只许纯中文。
                _emo = [e for e in ("❌", "✅", "⚠") if e in _wtext]
                check("公文报告：Word 结论列用纯文字，不带 emoji 字形",
                      bool(_wtext) and not _emo,
                      "无 emoji" if not _emo else "含 %s" % "".join(_emo))
                _rx = run([PY, gp, "--check", bad, "--report",
                           os.path.join(_td, "r.txt")])
                check("公文报告：不认识的扩展名直接拒绝，不猜格式",
                      _rx.returncode == 2 and "只支持" in (_rx.stderr or ""),
                      head_lines(_rx.stderr))

                # 接入核验引擎第四维：给 docx 应真跑，不给应如实标未启用
                vp = os.path.join(HERE, "verify.py")
                v1 = run([PY, vp, "--text", "测试", "--only", "fmt"])
                v2 = run([PY, vp, "--text", "测试", "--only", "fmt", "--docx", good])
                check("公文格式：未给 docx 时核验引擎如实标「未启用」",
                      "未启用" in (v1.stdout or ""), head_lines(v1.stdout))
                check("公文格式：给了 docx 后核验引擎第四维真跑（不再是占位）",
                      "GB/T 9704 版式" in (v2.stdout or "")
                      and "未启用" not in (v2.stdout or ""), head_lines(v2.stdout))
                import shutil as _sh
                _sh.rmtree(_td, ignore_errors=True)
            except ImportError:
                skip("公文格式：docx 体检（需 python-docx）")
    except Exception as e:
        check("公文格式引擎自检", False, repr(e))

    # --- 3.54 法规汇编引擎（引擎 17：编册，红线是「只搬运不撰写」）---
    print("\n[3.54] 法规汇编引擎（编册 + 红线：只搬运不撰写）")
    try:
        cp2 = os.path.join(HERE, "legal-compile.py")
        if not os.path.exists(cp2):
            check("法规汇编：脚本存在", False, "缺 scripts/legal-compile.py")
        else:
            check("法规汇编：脚本存在", True, "scripts/legal-compile.py")
            import tempfile as _tf2
            _ctd = _tf2.mkdtemp(prefix="compile-")

            # (a) 按主题汇编：必须成册——目录、正文、索引、附录齐备
            out1 = os.path.join(_ctd, "a.md")
            r = run([PY, cp2, "--ask", "竞业限制", "--title", "竞业限制法规汇编",
                     "--out", out1])
            md = ""
            if os.path.exists(out1):
                md = open(out1, encoding="utf-8").read()
            check("法规汇编：按主题成册，体例五段齐备（说明/目录/条文/索引/附录）",
                  r.returncode == 0 and all(k in md for k in
                                            ("一、编制说明", "二、目录", "三、条文",
                                             "四、条号索引", "五、附录")),
                  head_lines(md))
            check("法规汇编：每部法带版本与施行日（时效可核）",
                  "版本" in md and "施行" in md, head_lines(md))
            check("法规汇编：自报覆盖面，明说非法律全集",
                  "不是法律全集" in md, head_lines(md))

            # (b) 逐条指定：跨法、条号升序、区间紧凑
            out2 = os.path.join(_ctd, "b.md")
            r2 = run([PY, cp2, "--articles", "民法典:585,577 劳动合同法:23",
                      "--title", "跨法汇编", "--out", out2])
            md2 = open(out2, encoding="utf-8").read() if os.path.exists(out2) else ""
            check("法规汇编：逐条指定可跨法成册且条号升序",
                  r2.returncode == 0 and md2.index("第577条") < md2.index("第585条")
                  and "劳动合同法" in md2, head_lines(md2))

            # (c) 库外条号：明说未收录、列名、不补不替，退出码 1（全未收录不产空册）
            r3 = run([PY, cp2, "--articles", "民法典:99999", "--title", "空册",
                      "--out", os.path.join(_ctd, "c.md")])
            o3 = (r3.stdout or "") + (r3.stderr or "")
            check("法规汇编：库外条号明说未收录且不产空册（退出码 1）",
                  r3.returncode == 1 and "未收录" in o3 and "不凭记忆" in o3,
                  head_lines(o3))

            # (d) 部分未收录：命中照录、缺失逐条列名
            out4 = os.path.join(_ctd, "d.md")
            run([PY, cp2, "--articles", "民法典:585,99999", "--title", "部分",
                 "--out", out4])
            md4 = open(out4, encoding="utf-8").read() if os.path.exists(out4) else ""
            check("法规汇编：部分未收录时命中照录、缺失项在附录逐条列名",
                  "第585条" in md4 and "5.2 未收录" in md4 and "第99999条" in md4,
                  head_lines(md4))

            # (e) 红线：汇编全文不得出现结论性用语
            #     与 3.51 同理——法条原文里的话是法条自己的，先剔除再扫
            import importlib.util as _ilu3
            _sp3 = _ilu3.spec_from_file_location("_lc_probe", cp2)
            _lc = _ilu3.module_from_spec(_sp3)
            _sp3.loader.exec_module(_lc)
            _cdb = _lc.load_db()
            BANNED2 = ["建议", "评析", "我们认为", "本案", "胜诉", "败诉",
                       "风险等级", "综上", "因此可", "结论是", "应予认定",
                       "应认定", "构成违约", "属于违法", "宜认定", "不宜"]
            _pk, _ab = _lc.collect(_cdb, ask="个人信息", limit=20)
            _mdx, _st = _lc.build(_cdb, _pk, _ab, "红线自检", ask="个人信息")
            _scrub2 = _mdx
            for _r in _pk:
                _scrub2 = _scrub2.replace(_r["text"], "")
                _rq2 = _lc.ls.split_requirements(_r["text"])
                for _x in [_rq2["scene"]] + _rq2["reqs"] + _rq2["excepts"]:
                    if _x:
                        _scrub2 = _scrub2.replace(_x, "")
            _hit2 = [w for w in BANNED2 if w in _scrub2]
            check("法规汇编：脚本生成部分无结论性用语（只搬运不撰写）",
                  not _hit2 and _st["articles"] > 0, "越界: %s" % _hit2)

            # (f) docx 输出不得漏出 Markdown 标记
            try:
                out5 = os.path.join(_ctd, "e.docx")
                r5 = run([PY, cp2, "--ask", "竞业限制", "--title", "汇编 Word 版",
                          "--format", "docx", "--out", out5])
                if r5.returncode == 0 and os.path.exists(out5):
                    from docx import Document as _Doc
                    _d5 = _Doc(out5)
                    _ps5 = [p.text for p in _d5.paragraphs if p.text.strip()]
                    _leak = [x for x in _ps5 if "**" in x or "`" in x or "<sub>" in x]
                    check("法规汇编：Word 版不漏 Markdown 标记且正文非空",
                          not _leak and len(_ps5) > 5,
                          "残留 %d 处 / 段落 %d" % (len(_leak), len(_ps5)))
                else:
                    check("法规汇编：Word 版不漏 Markdown 标记且正文非空",
                          False, head_lines(r5.stderr))
            except ImportError:
                skip("法规汇编：Word 版（需 python-docx）")

            import shutil as _sh2
            _sh2.rmtree(_ctd, ignore_errors=True)
    except Exception as e:
        check("法规汇编引擎自检", False, repr(e))

    # --- 3.55 品牌头标（v3.35.0 起只出 banner-dark 一张）---
    # 历史教训两段都留着：skill-card.png 的生成器曾是临时脚本 make-card.py（从未入 git、
    # 用完即丢），v3.25.7 把五张图并入 make-header.py 并立守卫「卡片不许成孤儿」；
    # v3.35.0 明确撤销「五张」口径——仅 banner-dark 被 SKILL/README 顶部引用，其余四张是
    # 无引用孤儿图，白占 530 KB 包容量。守卫的下半句仍然有效：**删图须连生成器一起删**，
    # 否则下次重绘它们会长回来——本段四条用例把「只出一张」钉住，防口径悄悄回潮。
    print("\n[3.55] 品牌头标（1 张横幅，不含版本号）")
    try:
        _hd = os.path.join(work, "hdr")
        _lst = run([PY, os.path.join(HERE, "make-header.py"), "--list"])
        _items = [x.strip() for x in (_lst.stdout or "").splitlines() if x.strip().endswith(".png")]
        check("品牌头标：--list 只列 1 个产物且含 banner-dark.png（孤儿图不许悄悄回潮）",
              len(_items) == 1 and any("banner-dark.png" in x for x in _items),
              "%d 项：%s" % (len(_items), "、".join(os.path.basename(x) for x in _items)))
        run([PY, os.path.join(HERE, "make-header.py"), "--out", _hd])
        _card = os.path.join(_hd, "banner-dark.png")
        _ok, _detail, _spread = False, "横幅未生成", -1
        if os.path.exists(_card):
            from PIL import Image as _Im3
            _im3 = _Im3.open(_card)
            _gray = _im3.convert("L")
            _lo, _hi = _gray.getextrema()
            _spread = _hi - _lo
            _ok = (_im3.format == "PNG" and _im3.size == (1600, 420)
                   and _im3.info.get("Skill-Version") is None
                   and _im3.info.get("Header-Design") == "no-version")
            _detail = "%s %s 版本戳=%r 口径标记=%r（应为 None / no-version）" % (
                _im3.format, _im3.size, _im3.info.get("Skill-Version"),
                _im3.info.get("Header-Design"))
        check("品牌头标：横幅实跑生成（PNG 1600×420，**不带版本号**）", _ok, _detail)
        # 机制不许回潮：--version 已删除，传了必须非零退出。若改成"接受但忽略"，
        # 下一个人会以为版本还能烧进图里，于是又背上"每次迭代重绘图"的负担。
        _rv = run([PY, os.path.join(HERE, "make-header.py"),
                   "--out", os.path.join(work, "hdr-v0"), "--version", "v0.0.0"])
        check("品牌头标：--version 已移除（传了即报错，防版本戳机制悄悄加回）",
              _rv.returncode != 0, "exit=%s" % _rv.returncode)
        # 非空白：横幅由多色区块与文字构成，灰度极差过小＝只出了一张底色
        check("品牌头标：横幅非空白（灰度极差 > 60，防生成一张纯色图）",
              _spread > 60, "灰度极差 %d" % _spread)
    except Exception as e:
        check("品牌头标自检", False, repr(e))

    # --- 3.56 出包裁剪（version.json 只带 latest，history 不随技能分发）---
    # 决策依据：history 是发布侧演进记录，与 VERSION.md 重复维护必分家（v3.25.7 实测断档）；
    # 使用者只需 latest。这里钉住裁剪函数与出包自检两头，防有人「顺手把 history 加回来」。
    print("\n[3.56] 出包裁剪（包内 version.json 只带 latest）")
    try:
        import importlib.util as _iu3
        _sp3 = _iu3.spec_from_file_location("_pk3", os.path.join(HERE, "pack.py"))
        _pk3 = _iu3.module_from_spec(_sp3)
        _sp3.loader.exec_module(_pk3)
        _raw = '{"latest":{"version":"v1.0.0"},"history":[{"version":"v0.9.0"}]}'
        _cut = _pk3.strip_version_history(_raw)
        _noop = _pk3.strip_version_history('{"latest":{"version":"v1.0.0"}}')
        check("出包：version.json 裁掉 history 且保留 latest；无 history 时不动（返回 None）",
              _cut is not None and "history" not in _cut and "v1.0.0" in _cut and _noop is None,
              (_cut or "").replace("\n", " ")[:90])
        _src = open(os.path.join(HERE, "pack.py"), encoding="utf-8").read()
        check("出包：自检函数含「包内不得含 history」判据（裁剪失效能在出包时拦下）",
              "仍含 history" in _src and "strip_history" in _src, "")
    except Exception as e:
        check("出包裁剪自检", False, repr(e))

    # --- 3.57 分包副本自证（history 不进包，但副本要能说清沿革在哪）---
    # 背景（千问办公实测）：pack.py 从 v3.25.8 起按设计剥离 history，而 check.py 要求
    # history 必须存在 → 同一份 check.py，开发源 0 错、装好的副本必红，四个版本都如此，
    # 只是此前从没人在**产物**上跑过门禁。修法是让包自带 `_分发副本: true` 标记自证身份。
    # 这里做真副本双向验证：有标记＝分发态须过；无标记且无 history＝开发源须报错。
    print("\n[3.57] 分包副本自证（历史版本信息不对外提供）")
    _tmp4 = None
    try:
        import importlib.util as _iu4, shutil as _sh4, tempfile as _tf4
        _sp4 = _iu4.spec_from_file_location("_pk4", os.path.join(HERE, "pack.py"))
        _pk4 = _iu4.module_from_spec(_sp4)
        _sp4.loader.exec_module(_pk4)
        _cut2 = json.loads(_pk4.strip_version_history(
            '{"latest":{"version":"v1.0.0"},"history":[{"version":"v0.9.0"}]}'))
        check("出包：裁剪后带 `_分发副本: true` 标记（副本能自证「不提供历史版本信息」）",
              _cut2.get("_分发副本") is True and "history" not in _cut2,
              json.dumps(_cut2, ensure_ascii=False)[:90])
        _root4 = os.path.dirname(HERE)
        # 本目录的形态决定期望方向：**开发源**（有 history）→ 源侧断言须放行；
        # **分发副本**（实例已按发布链转形态，无 history）→ 源侧断言须拒。
        # 两个方向都验，才证明这条断言真在拦，而不是恒返回空表（12.5.4 假绿）。
        try:
            _is_dist4 = (json.load(open(os.path.join(_root4, "version.json"),
                                        encoding="utf-8")).get("_分发副本") is True)
        except Exception:
            _is_dist4 = False
        _srcbad = _pk4.verify_source_manifest(_root4)
        if _is_dist4:
            check("出包：分发副本（无 history）当出包源时源侧断言须拒——证明它真在拦",
                  _srcbad != [], "未拦（假绿）：%s" % (str(_srcbad)[:80]))
        else:
            check("出包：源侧断言认「源里有 history」为通过（包内仍会自动剥离）",
                  _srcbad == [], str(_srcbad)[:90])
        check("出包：FULL_FILES 不含 VERSION.md（沿革不随包）",
              "VERSION.md" not in _pk4.FULL_FILES, str(_pk4.FULL_FILES)[:70])
        _tmp4 = _tf4.mkdtemp(prefix="dcr_dist_")
        _dst4 = os.path.join(_tmp4, "doc-compliance-review")
        _sh4.copytree(_root4, _dst4,
                      ignore=_sh4.ignore_patterns("__pycache__", "_发布包", ".git"))
        # 模拟真实分发包：沿革不随包，先把 VERSION.md 拿掉
        # 源侧指纹台账自洽（v3.26.3）：台账随包分发，陈旧就会随包发出——装包的人
        # 跑 check.py 会先看到一条"脚本已被修改"的警告，而退出码是 0（假绿的经典形态）。
        _if_ok = _pk4.verify_integrity_fresh(_root4)
        check("出包：源侧台账与脚本自洽时放行（陈旧台账会随包发出）",
              _if_ok == [], str(_if_ok)[:90])
        _dirty4 = os.path.join(_dst4, "scripts", "guard.py")
        _bak4 = open(_dirty4, encoding="utf-8").read()
        open(_dirty4, "a", encoding="utf-8").write("\n# 冒烟注入：改了脚本但不同步重签台账\n")
        _if_bad = _pk4.verify_integrity_fresh(_dst4)
        open(_dirty4, "w", encoding="utf-8").write(_bak4)
        check("出包：脚本改了却未重签台账须拒包——证明这条断言真在拦（不是恒返空表）",
              _if_bad != [], "返回：%s" % (str(_if_bad)[:80]))
        _vm4 = os.path.join(_dst4, "VERSION.md")
        _had_vm = os.path.exists(_vm4)
        if _had_vm:
            os.remove(_vm4)
        _vj4 = os.path.join(_dst4, "version.json")
        _d4 = json.loads(open(_vj4, encoding="utf-8").read())
        _d4.pop("history", None)
        _d4["_分发副本"] = True
        open(_vj4, "w", encoding="utf-8").write(
            json.dumps(_d4, ensure_ascii=False, indent=2) + "\n")
        _r4 = run([PY, os.path.join(_dst4, "scripts", "check.py")])
        check("分包副本（无 history／无 VERSION.md／有标记）跑 check.py 须 0 错"
              "——千问办公「装完即红」的回归",
              _r4.returncode == 0,
              tail_line(_r4.stdout) + " " + tail_line(_r4.stderr))
        # 反向：把沿革塞回分发包 → 必须报错（「沿革不给看」不能只靠出包时自觉）。
        # 分发副本里没有 VERSION.md 可拷，就写一个最简的顶上——判据是「包里不许出现这个文件名」，
        # 与内容无关。**不得因"没有源文件"就跳过本项**，那会让两档项数不守恒。
        if _had_vm:
            _sh4.copyfile(os.path.join(_root4, "VERSION.md"), _vm4)
        else:
            open(_vm4, "w", encoding="utf-8").write("# 版本沿革（测试用空壳）\n")
        _r6 = run([PY, os.path.join(_dst4, "scripts", "check.py")])
        check("分发包里塞回 VERSION.md 须报错——沿革不随包不能只靠自觉",
              _r6.returncode != 0 and "VERSION.md（版本沿革）" in (_r6.stdout or ""),
              tail_line(_r6.stdout))
        os.remove(_vm4)
        _d4.pop("_分发副本", None)
        open(_vj4, "w", encoding="utf-8").write(
            json.dumps(_d4, ensure_ascii=False, indent=2) + "\n")
        # 还原成「开发源」形态：VERSION.md 必须在（源侧沿革是维护真源）
        if _had_vm:
            _sh4.copyfile(os.path.join(_root4, "VERSION.md"), _vm4)
        _r5 = run([PY, os.path.join(_dst4, "scripts", "check.py")])
        check("开发源（无 history 且无标记）跑 check.py 须报错"
              "——防有人把源的 history 删了还一路绿",
              _r5.returncode != 0 and "缺 history" in (_r5.stdout or ""),
              tail_line(_r5.stdout))
    except Exception as e:
        check("分包副本自证", False, repr(e))
    finally:
        if _tmp4:
            import shutil as _sh5
            _sh5.rmtree(_tmp4, ignore_errors=True)

    # --- 3.58 编码链（非 UTF-8 环境下门禁不得误诊）---
    print("\n[3.58] 编码链（中文 Windows／GBK 环境）")
    try:
        # 千问办公实测（v3.26.2）：装好的副本在 GBK 控制台下跑 check.py 报两条 [E]——
        # 「条号对位自检输出无法解析（脚本可能崩了）」与「巡检自检缺少关键判据项，
        # 判据被删或改名」。两条**都是误诊**：子脚本没自钉 stdout，按 GBK 写出，
        # 父侧 UTF-8 解出 U+FFFD，三条判据一条都匹配不上 → 被说成「判据被删」。
        # 开发侧（Linux 全 UTF-8）永远复现不了，这是「在我机器上是好的」的又一形态。
        # 这里用 PYTHONIOENCODING=gbk 精确复现该环境，要求 0 错且输出无替换符。
        _env_gbk = dict(os.environ, PYTHONIOENCODING="gbk")
        _rg = subprocess.run([PY, os.path.join(HERE, "check.py")], capture_output=True,
                             text=True, encoding="utf-8", errors="replace",
                             env=_env_gbk, timeout=240)
        _og = (_rg.stdout or "") + (_rg.stderr or "")
        check("GBK 环境跑 check.py 须 0 错且无乱码——复现千问「判据被删」误报",
              _rg.returncode == 0 and "\ufffd" not in _og,
              tail_line(_og))
        _nopin = []
        for _fn in sorted(os.listdir(HERE)):
            if not _fn.endswith(".py"):
                continue
            with open(os.path.join(HERE, _fn), encoding="utf-8", errors="replace") as _fh:
                if "stdout.reconfigure" not in _fh.read():
                    _nopin.append(_fn)
        check("全部脚本自钉 stdout 编码（被 spawn 时不会按 locale 写出）",
              not _nopin, "、".join(_nopin))
    except Exception as e:
        check("编码链", False, repr(e))

    # --- 3.59 产物验收（验交付物，不验产地）---
    # 背景：发布链此前只验开发源与运行实例，两者都是"自家的地盘"，产物只是被**假定**与源一致。
    # 这个假定一直成立到它不成立为止——「装好的副本跑门禁必红」连存四个版本无人知，正是因为
    # **从没人在产物上跑过**。这一节改真出包、真解包、真跑，不再用"拷目录模拟产物"。
    print("\n[3.59] 产物验收（解包即验，不用目录模拟）")
    _tmp6 = None
    try:
        import importlib.util as _iu6, tempfile as _tf6, contextlib as _ctx6, io as _io6
        _root6 = os.path.dirname(HERE)
        # 出包只能从**开发源**出：分发副本没有 history（沿革不外泄），源侧断言会正当地拒包。
        # 故在实例（分发态）里跑冒烟时这两项记 SKIP 而非 FAIL——这不是缺陷，是设计。
        _is_dist6 = False
        try:
            _is_dist6 = (json.load(open(os.path.join(_root6, "version.json"),
                                        encoding="utf-8")).get("_分发副本") is True)
        except Exception:
            pass
        if _is_dist6:
            skip("产物验收：真出包（分发副本无沿革，不能当出包源——出包只在开发源做）")
            skip("产物验收：源有沿革而产物没有（同上，需出包源）")
        else:
            _tmp6 = _tf6.mkdtemp(prefix="dcr_packopt_")
            _sp6 = _iu6.spec_from_file_location("_pk6", os.path.join(HERE, "pack.py"))
            _pk6 = _iu6.module_from_spec(_sp6)
            _sp6.loader.exec_module(_pk6)
            _log6 = _io6.StringIO()
            with _ctx6.redirect_stdout(_log6):      # 出包日志不进冒烟输出，失败时再取尾行
                # tag 显式传（不靠默认值）：默认值写死过一次 "v3.0.0"，打出错版本的包是静默的
                _ok6 = _pk6.build(_root6, _tmp6, tag=_pk6.read_skill_version(_root6), fmt="zip")
            _z6 = [os.path.join(_tmp6, f) for f in sorted(os.listdir(_tmp6))
                   if f.endswith(".zip")]
            _tail6 = (_log6.getvalue().strip().splitlines() or [""])[-1]
            check("产物验收：真出包须通过（出包末尾自动解包、在副本里跑门禁）",
                  bool(_ok6) and len(_z6) == 1, _tail6[:110])
            if _z6:
                _sp7 = _iu6.spec_from_file_location("_vd6", os.path.join(HERE, "verify-dist.py"))
                _vd6 = _iu6.module_from_spec(_sp7)
                _sp7.loader.exec_module(_vd6)
                _e6 = _vd6.verify_artifact(_z6[0], gate=False, quiet=True)
                _srcvm = os.path.exists(os.path.join(_root6, "VERSION.md"))
                check("产物验收：源里有 VERSION.md／history，产物里都没有（剥离在产物上可验）",
                      not _e6 and _srcvm, "源有 VERSION.md=%s；产物问题 %s" % (_srcvm, _e6[:2]))
    except Exception as e:
        check("产物验收", False, repr(e))
    finally:
        if _tmp6:
            shutil.rmtree(_tmp6, ignore_errors=True)

    print("\n[3.59b] 产物验收判据自测（变异注入）")
    try:
        _r7 = run([PY, os.path.join(HERE, "verify-dist.py"), "--selftest"])
        check("产物验收判据有区分度：七类注入逐项命中、对照组零误报（不是「跑了就绿」）",
              _r7.returncode == 0 and "全部通过" in (_r7.stdout or ""), tail_line(_r7.stdout))
    except Exception as e:
        check("产物验收判据自测", False, repr(e))

    # --- [3.60]–[3.65] 六组注入统一改走「整目录镜像副本」----------------------
    # 铁律 16.2：注入须在副本里做，且「副本操作不得污染正式文件（改完校验源码哈希未变）」。
    # 此前这六组是「原地改正式文件 + finally 还原」——正常收工能还原，但异常中断
    # （Ctrl-C／超时／进程被杀）时 finally 不执行，污染就固化在装机侧：2026-11-08
    # 全检实测，运行实例 README.md:66 残留 [3.65] 的注入值 169 条（应为 159 条）。
    # 现改为：整目录镜像到临时副本 → 只改副本 → 跑**副本自带的 check.py**（它按
    # __file__ 反推技能根，读到的正是副本里的文档；已实证干净副本 0 错 0 警）→
    # 还原副本。正式文件全程只读，段末另有一条哈希守恒用例把这件事钉成守卫。
    _MROOT = tempfile.mkdtemp(prefix="dcr-gate-mirror-")
    _mr = os.path.join(_MROOT, "doc-compliance-review")
    shutil.copytree(os.path.dirname(HERE), _mr,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))
    _GATE = os.path.join(_mr, "scripts", "check.py")
    _MDOCS = ("SKILL.md", "README.md", "文档合规审查助手AI合同提示词版.md",
              "core/01-general-risk-rules.md")

    def _fhash(rel):
        return hashlib.sha256(
            open(os.path.join(os.path.dirname(HERE), rel), "rb").read()).hexdigest()

    _MH0 = {r: _fhash(r) for r in _MDOCS}

    print("\n[3.60] 交互降级（清单一律无伪控件符号 · 选不中即逐条问）")
    _skp = os.path.join(_mr, "SKILL.md")
    _skbak = None
    try:
        _skbak = open(_skp, "rb").read()
        _skt = _skbak.decode("utf-8")
        check("SKILL.md 有「交互失败降级·逐条提问」条款，且给了可直接照做的版式",
              "交互失败降级" in _skt and "逐条" in _skt and "（共 11 题）" in _skt, "")
        # 负向注入：把伪控件符号塞回清单 → **不自己造判据**，直接看门禁输不输出。
        # 这一项验的是「那条判据有区分度」，不是重写一遍判据（13.2 边界：不与通用门禁重复造判据）。
        _skbad = _skt.replace("基础层（默认 A，不可取消）：A 通用版 ｜ B 私有库",
                              "基础层（默认 A，不可取消）：☐A 通用版  ☐B 私有库", 1)
        if _skbad == _skt:
            check("负向注入的锚点仍在（清单基础层那一行未被改写过）", False,
                  "锚点丢失，注入无效")
        else:
            open(_skp, "wb").write(_skbad.encode("utf-8"))
            _r8 = run([PY, _GATE])
            check("把 ☐ 塞回清单，门禁须报错——证明「无伪控件符号」是真在查（不是恒绿）",
                  _r8.returncode != 0 and "伪控件" in (_r8.stdout or ""),
                  tail_line(_r8.stdout))
    except Exception as e:
        check("交互降级", False, repr(e))
    finally:
        if _skbak is not None:
            open(_skp, "wb").write(_skbak)      # 无论成败都按字节还原，正式文件全程只读（只动副本）

    print("\n[3.61] 提示词版正向断言（默认项不得含做不出的类型 · 行业须 9 个）")
    _pvp = os.path.join(_mr, "文档合规审查助手AI合同提示词版.md")
    _pvbak = None
    try:
        _pvbak = open(_pvp, "rb").read()
        _pvt = _pvbak.decode("utf-8")
        # 逐条注入、逐条还原：两次注入不叠加，且**只读门禁输出**，不自己重写判据（13.2 边界）。
        # 这两条正好对应两类病害：①「默认要求做一件做不到的事」（逻辑不自洽）；
        # ②「库数少了一个」（数字口径漂移）——都是文案改一半就复发的。
        for _tag, _old, _new, _kw in [
            ("默认交付物含本版做不出的 B 类", "不选则默认出 A", "不选则默认出 A、B",
             "默认交付物含本版做不出的"),
            ("行业清单缺「建筑地产」", "建筑地产", "其他行业", "缺「建筑地产」"),
            # v3.47.1：顶层作答方式退回数字主写法须报（字母化的答法断层）。
            ("顶层作答退回「回数字即可」", "回字母即可", "回数字即可",
             "顶层作答方式仍把「回数字即可」当主写法"),
            ("顶层作答删掉字母连写示例 4CE", "4CE", "4选3,5",
             "顶层作答方式未以字母连写为主写法"),
        ]:
            if _old not in _pvt:
                check("提示词版注入锚点仍在（%s）" % _tag, False, "锚点丢失，注入无效")
                continue
            open(_pvp, "wb").write(_pvt.replace(_old, _new).encode("utf-8"))
            _r9 = run([PY, _GATE])
            open(_pvp, "wb").write(_pvbak)
            check("注入[%s] 门禁须报错——证明这条正向断言有区分度（不是恒绿）" % _tag,
                  _r9.returncode != 0 and _kw in (_r9.stdout or ""),
                  tail_line(_r9.stdout))
    except Exception as e:
        check("提示词版正向断言", False, repr(e))
    finally:
        if _pvbak is not None:
            open(_pvp, "wb").write(_pvbak)      # 无论成败都按字节还原，正式文件全程只读（只动副本）

    print("\n[3.62] 功能菜单完整性（引擎在用，就必须在菜单里点得到）")
    # v3.54.0 入口再拆一层后，菜单全文已移入 references/full-spec.md，入口只留
    # `fast.py menu` 指针。判据跟着内容走：读完整规范而非入口，否则入口一瘦身就误报
    # （内容并没丢，只是换了文件）。门禁 check.py 同样读「入口＋完整规范」合并体，
    # 故注入改坏 full-spec 里的菜单后，门禁仍会报错——区分度断言依旧成立。
    _skp = os.path.join(_mr, "references", "full-spec.md")
    _skbak = None
    try:
        _skbak = open(_skp, "rb").read()
        _skt = _skbak.decode("utf-8")
        _mm = re.search(r"【Q1 · 本技能功能 · 请单选[^\n]*\n(.*?)\n```", _skt, re.S)
        _blk = _mm.group(1) if _mm else ""
        # 选项字母化后（v3.46.0）：菜单项编号是字母，数字只用于题号。
        # v3.47.3 加 W「口径归纳入库」→ 23 项；v3.47.16 加 X「快速审查合同」→ 24 项；
        # v3.47.17 加 Z「快速阅读文档」→ 25 项；v3.47.22 体检迁出、Z 顶上变 Y，
        # 菜单回到 25 项 A–Y。**加菜单项必须同步这一行**，否则这项就成了恒绿装饰。
        _lets = re.findall(r"(?m)^\s*([A-Z])\.\s", _blk)
        _idx = [ord(c) - 65 for c in _lets]
        # 编号连续是硬要求：跳号的话用户回「M」会打空，而菜单看上去毫无异样
        check("功能菜单 25 项、编号 A–Y 连续",
              len(_idx) == 25 and _idx == list(range(25)),
              "实有 %d 项：%s" % (len(_idx), "".join(_lets)))
        # 七类曾漏掉（或从未有过入口）的能力必须在场——正面断言，缺一项即红
        _need = ["格式转换", "OCR", "结构化", "法规检索", "法规汇编", "引用核验", "公文写作", "合规咨询",
                 "快速阅读文档"]
        _lost = [k for k in _need if k not in _blk]
        check("菜单含曾漏掉的七类能力入口＋快速阅读（Y 项）",
              not _lost, "缺：%s" % "、".join(_lost) if _lost else "八项齐备")
        # 区分度：把「法规检索」那一行删掉，门禁必须报错——否则上面两条只是恒绿的装饰
        _line = re.search(r"(?m)^\s*[A-Z]\.\s*法规检索.*\n", _blk)
        if _line:
            open(_skp, "wb").write(
                _skt.replace(_blk, _blk.replace(_line.group(0), "", 1), 1).encode("utf-8"))
            _r62 = run([PY, _GATE])
            open(_skp, "wb").write(_skbak)
            check("注入[菜单删「法规检索」] 门禁须报错——证明这条断言有区分度",
                  _r62.returncode != 0 and "法规检索" in (_r62.stdout or ""),
                  tail_line(_r62.stdout))
        else:
            check("注入锚点：菜单里的「法规检索」行仍在", False, "锚点丢失，注入无效")
        # 区分度：删掉 Y「快速阅读文档」——门禁必须报（新增能力不许只写在正文里）
        _zline = re.search(r"(?m)^\s*Y\.\s*快速阅读文档.*\n", _blk)
        if _zline:
            open(_skp, "wb").write(
                _skt.replace(_blk, _blk.replace(_zline.group(0), "", 1), 1).encode("utf-8"))
            _r62z = run([PY, _GATE])
            open(_skp, "wb").write(_skbak)
            check("注入[菜单删「快速阅读文档」] 门禁须报错——证明 Y 项不是恒绿装饰",
                  _r62z.returncode != 0 and "快速阅读" in (_r62z.stdout or ""),
                  tail_line(_r62z.stdout))
        else:
            check("注入锚点：菜单里的「Y. 快速阅读文档」行仍在", False, "锚点丢失，注入无效")
        # 题头作答口径（v3.47.19 实测发现）：菜单块是使用者看到的**第一个作答提示**。
        # 这里若写「回数字」，后面一整串字母题（涉密门 A/B、性质 A–D、库 A–L…）全被教错；
        # 旧项号「按 5 文档审查」同理——项号字母化后该写 F，写数字等于指一条不存在的路。
        _head = re.search(r"【Q1 · 本技能功能[^\n]*】", _skt)
        _h = _head.group(0) if _head else ""
        check("菜单题头写「回字母即可」、默认去向写「按 F 文档审查」",
              ("回字母即可" in _h) and ("回数字" not in _h) and ("按 F 文档审查" in _blk),
              "题头〔%s〕／默认行%s" % (_h or "未找到",
                                       "在" if "按 F 文档审查" in _blk else "缺"))
        _hbad = _skt.replace("【Q1 · 本技能功能 · 请单选（回字母即可）】",
                             "【Q1 · 本技能功能 · 请单选（回数字即可）】", 1)
        if _hbad != _skt:
            open(_skp, "wb").write(_hbad.encode("utf-8"))
            _r19 = run([PY, _GATE])
            open(_skp, "wb").write(_skbak)
            check("注入[菜单题头改回「回数字」] 门禁须报错——证明作答口径有守卫",
                  _r19.returncode != 0 and "回数字" in (_r19.stdout or ""),
                  tail_line(_r19.stdout))
        else:
            check("注入锚点：菜单题头的「回字母即可」写法仍在", False, "锚点丢失，注入无效")
    except Exception as e:
        check("功能菜单完整性", False, repr(e))
    finally:
        if _skbak is not None:
            open(_skp, "wb").write(_skbak)      # 无论成败按字节还原，正式文件全程只读（只动副本）

    print("\n[3.63] frontmatter 平台必填字段（缺一个，平台就整包拒收）")
    # 背景（这条守卫的来历，别删）：v3.26.5 因「两段中文长文重复」把 `description_zh`
    # 整个删了，还在门禁里写了**负向断言**防回潮——结果是把包做成了平台必然拒收的包：
    # 开放平台字段表里 `description_zh` 是必填，缺失时解析器报
    # 「缺少 Skill 中文描述(description_zh)」。本地门禁全绿，因为它只认我们自己的断言。
    # 真病是「两个字段写成同一份长文」，修法是各归其位，不是删掉一个。
    _skp2 = os.path.join(_mr, "SKILL.md")
    _bak2 = None
    try:
        _bak2 = open(_skp2, "rb").read()
        _txt2 = _bak2.decode("utf-8")
        _fm2 = re.search(r"^---\n(.*?)\n---", _txt2, re.S)
        _fmb2 = _fm2.group(1) if _fm2 else ""

        def _val(k):
            m = re.search(r"^%s:\s*(.*)$" % re.escape(k), _fmb2, re.M)
            if not m:
                return None
            v = m.group(1).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            return v

        # 平台字段表里的必填项（不含 allowed-tools / examples_* 这两组选填）
        # 2026-10-30 起 `slug` 也是必填：`name` 改承担中文显示名，ASCII 标识独立成字段
        _must = ["name", "slug", "display_name", "display_name_en", "description",
                 "description_zh", "description_en", "version", "author"]
        _gone = [k for k in _must if _val(k) is None]
        check("frontmatter 平台必填 9 字段齐备（name/slug/两个展示名/三个描述/version/author）",
              not _gone, "缺：%s" % "、".join(_gone) if _gone else "九项齐备")

        # 命名分工：slug 必须是 kebab-case；name 可中文（允许不强制），只需无文件名非法字符
        _n2, _s2 = _val("name") or "", _val("slug") or ""
        check("slug 是 kebab-case（小写＋单连字符），name 非空且无文件名非法字符",
              bool(_n2) and not re.search(r'[\\/:*?"<>|]', _n2)
              and bool(re.match(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", _s2)),
              "name=%s｜slug=%s" % (_n2, _s2))

        # 区分度注入一：slug 写成中文，门禁必须报（kebab-case 断言真的在跑）
        open(_skp2, "wb").write(
            re.sub(r"(?m)^slug:.*$", "slug: 文档合规审查", _txt2).encode("utf-8"))
        _rslug = run([PY, _GATE])
        check("slug 写成中文 → 门禁报「不合 kebab-case」",
              _rslug.returncode != 0 and "kebab-case" in _rslug.stdout,
              "退出码 %d" % _rslug.returncode)

        # 区分度注入二：slug 用下划线——看着像 slug，其实不合 kebab-case（kebab 不是「随手一个 ASCII」）
        open(_skp2, "wb").write(
            re.sub(r"(?m)^slug:.*$", "slug: doc_compliance_review", _txt2).encode("utf-8"))
        _rslug2 = run([PY, _GATE])
        check("slug 用下划线 → 门禁报「不合 kebab-case」（区分 snake_case 与 kebab-case）",
              _rslug2.returncode != 0 and "kebab-case" in _rslug2.stdout,
              "退出码 %d" % _rslug2.returncode)

        # 区分度注入三：name 含半角冒号——最阴的一条，_safe_name 会静默剔除它
        open(_skp2, "wb").write(
            re.sub(r"(?m)^name:.*$", "name: 文档:合规审查", _txt2).encode("utf-8"))
        _rname = run([PY, _GATE])
        check("name 含半角冒号 → 门禁报「文件名非法字符」（_safe_name 会静默剔除）",
              _rname.returncode != 0 and "文件名非法字符" in _rname.stdout,
              "退出码 %d" % _rname.returncode)

        _zh2, _en2 = _val("description_zh") or "", _val("description_en") or ""
        check("description_zh 是简短介绍（≤200 字），不是触发长文的复制品",
              _zh2 and len(_zh2) <= 200, "当前 %d 字" % len(_zh2))
        check("description_en 是英文简介（≤700 字符），不是 description 的译本",
              _en2 and len(_en2) <= 700, "当前 %d 字符" % len(_en2))

        # 区分度注入一：删掉 description_zh，门禁必须报
        open(_skp2, "wb").write(re.sub(r"(?m)^description_zh:.*\n", "", _txt2).encode("utf-8"))
        _r63 = run([PY, _GATE])
        open(_skp2, "wb").write(_bak2)
        check("注入[删 description_zh] 门禁须报「缺 description_zh」——"
              "这正是 v3.26.5 犯过的错，不能再静默通过",
              _r63.returncode != 0 and "description_zh" in (_r63.stdout or ""),
              tail_line(_r63.stdout))

        # 区分度注入二：把 description_zh 抄成 description 的长文，门禁必须报超长
        _d2 = _val("description") or ""
        open(_skp2, "wb").write(
            re.sub(r"(?m)^description_zh:.*$", "description_zh: " + _d2, _txt2).encode("utf-8"))
        _r63b = run([PY, _GATE])
        open(_skp2, "wb").write(_bak2)
        check("注入[description_zh 抄成长文] 门禁须报超 200 字——防「各归其位」退回「各写一遍」",
              _r63b.returncode != 0 and "200" in (_r63b.stdout or ""),
              tail_line(_r63b.stdout))
    except Exception as e:
        check("frontmatter 平台必填字段", False, repr(e))
    finally:
        if _bak2 is not None:
            open(_skp2, "wb").write(_bak2)

    print("\n[3.64] 提问结构：一个提问只装一个答案维度（v3.26.9）")
    # 背景（别删）：实测出现过把「审查尺度（粗细）」与「谈判地位（强弱）」合成一张卡片，
    # 只给「中性·强势方／中性·均衡／严苛·强势方／宽松·弱势方」四个组合选项——
    # 3 档 × 4 档 = 12 种组合只给 4 个，用户想选的「严苛·均衡」根本没得选，
    # 还被迫在一个动作里同时决定两件事。文本早就分成两问（清单第 6、7 项），
    # 是**举例写法**「组合皆合法」被照抄成了选项清单。三项判据各自独立，缺一即留缺口。
    _sk64 = os.path.join(_mr, "SKILL.md")
    _fs64 = os.path.join(_mr, "references", "full-spec.md")
    _b64 = None
    try:
        _b64 = open(_sk64, "rb").read()
        # 读合并体做存在性断言：入口瘦身后口径句（1.6 禁令等）已搬到 full-spec.md。
        _t64 = _read_skill_full(_sk64)
        _lack = [n for n, k in (("总纲通则", "一个提问只装一个答案维度"),
                                ("1.6 禁令", "不得合并成一题"),
                                ("举例声明", "不是候选项")) if k not in _t64]
        check("两轴分两问：总纲通则 ＋ 1.6 禁令 ＋ 举例已声明非选项（三项齐备）",
              not _lack, ("缺：%s" % "、".join(_lack)) if _lack else "三项齐备")

        def _inj64(name, needle, repl, want):
            """改坏副本里含锚点的那份文件 → 跑副本门禁 → 按字节还原。

            入口瘦身后锚点可能在 SKILL.md 入口，也可能在 references/full-spec.md。
            check.py 读「入口＋完整规范」合并体，改任一份都能触发守卫；
            但必须改**含锚点的那一份**——把合并体整段写回 SKILL.md 会毁掉入口结构。
            替换未命中判「锚点漂移」，不判据失效。
            """
            # 锚点可能在入口、完整规范、或**两份都有**——合并体里只要还有一份
            # 守卫就不报错，故两块凡出现 needle 全部替换，并逐个记录原文用于还原。
            targets = [p for p in (_sk64, _fs64)
                       if os.path.exists(p) and needle in open(p, encoding="utf-8").read()]
            if not targets:
                check("注入[%s] 锚点" % name, False, "锚点漂移，注入无效（先修锚点再谈判据）")
                return
            backups = {p: open(p, "rb").read() for p in targets}
            for p in targets:
                cur = backups[p].decode("utf-8")
                open(p, "wb").write(cur.replace(needle, repl).encode("utf-8"))
            try:
                _r = run([PY, _GATE])
            finally:
                for p, orig in backups.items():
                    open(p, "wb").write(orig)
            check("注入[%s] 门禁须报错——证明判据有区分度" % name,
                  _r.returncode != 0 and want in (_r.stdout or ""), tail_line(_r.stdout))

        _inj64("删总纲通则", "一个提问只装一个答案维度（禁止把两个正交维度合成一题）",
               "（已删）", "一个提问只装一个答案维度")
        _inj64("删 1.6 禁令", "**两问必须分开出——不得合并成一题、一屏或一组组合选项。**",
               "**两问尽量分开出。**", "不得合并成一题")
        _inj64("塞组合选项行", "**轴一 · 审查尺度（粗细：基准单选 ＋ 侧重多选）**",
               "1. 中性·强势方\n**轴一 · 审查尺度（粗细：基准单选 ＋ 侧重多选）**",
               "组合选项")
        _inj64("删举例声明", "不是候选项清单，不得照抄成选项", "可以照抄成选项", "不是候选项")

        # 审查尺度题专用字母 a–h（v3.45.0）：这一题一屏装两组选项（基准 3＋侧重 5），
        # 数字会与「题号 1–11」撞形——模式 2 速记 `6:2,5,6` 看不出哪个是题号。
        # 正向锁两处同套（清单第 6 题、1.6 问答块），反向证明判据有区分度。
        check("尺度题选项用字母 A–H（清单与 1.6 两处同套，无数字残留）",
              "基准（只选一个，定整体口径）：A 严苛" in _t64
              and "  A. 严苛 —— 逐条零容忍" in _t64
              and "H 自定义（须打字）" in _t64,
              "两处编号不同套，或仍是数字")
        _inj64("尺度题清单回退数字", "基准（只选一个，定整体口径）：A 严苛",
               "基准（只选一个，定整体口径）：1 严苛", "第 6 题")
        _inj64("尺度题问答块回退数字", "  A. 严苛 —— 逐条零容忍",
               "  1. 严苛 —— 逐条零容忍", "1.6 尺度问答块")
    except Exception as e:
        check("提问结构：一屏一维度", False, repr(e))
    finally:
        if _b64 is not None:
            open(_sk64, "wb").write(_b64)      # 无论成败按字节还原，正式文件全程只读（只动副本）

    print("\n[3.65] 文档数字守卫的区分度（159 条 / 交付物类数 / 计数口径分组）")
    # 背景（H-15 收口，2026-11-06）：这三个数字此前**没有守卫**——文档写 159 的 12 行里，
    # 门禁只咬住「规则数 N」与「通用库 N 条」两种措辞，SKILL.md 5 行全漏；`10 类` 18 处零守卫；
    # `core/01` 第 9 行的「计数口径」与第 8 行的「规则数」是同一事实两处写，只查了一处。
    # 而 README 对外写着「规则条数（159 条）已纳入常驻校验」——**承诺大于实际**（25.3）。
    # 补完守卫后，此处按 16.2 钉住"它真的拦得住"：逐条改坏一处，门禁须报错且报出该条专属措辞。
    # 只读副本门禁输出、不自己重写判据（13.2 边界）；改坏的是镜像副本，不是正式文件。
    for _rel, _old, _new, _tag, _kw in [
        ("SKILL.md", "159 条、内置 9 个行业库", "169 条、内置 9 个行业库",
         "SKILL 数字清单里的规则条数", "通用规则条数失准"),
        ("README.md", "**159 条** | **只读**", "**169 条** | **只读**",
         "README 表格单元格里的规则条数", "通用规则条数失准"),
        ("SKILL.md", "**10 类全脱**：＋ 信用代码", "**11 类全脱**：＋ 信用代码",
         "对外出域脱敏类数", "交付物类型／脱敏类数失准"),
        ("SKILL.md", "10 类交付物（多选）× 8 格式家族", "9 类交付物（多选）× 8 格式家族",
         "交付物类型数", "交付物类型／脱敏类数失准"),
        ("core/01-general-risk-rules.md", "·F29·", "·F28·",
         "计数口径的明细加总", "计数口径"),
        ("core/01-general-risk-rules.md", "21 个组全覆盖", "22 个组全覆盖",
         "计数口径的组数", "计数口径"),
    ]:
        # 入口瘦身后，SKILL.md 项里的数字锚点已搬到 references/full-spec.md：
        # 锚点在哪就改哪（check.py 读「入口＋完整规范」合并体，改 full-spec.md
        # 同样能触发数字守卫），否则「锚点丢失，注入无效」。
        _rel65 = _rel
        if _rel == "SKILL.md":
            _entry = open(os.path.join(_mr, "SKILL.md"), encoding="utf-8").read()
            if _old not in _entry:
                _rel65 = "references/full-spec.md"
        _p65 = os.path.join(_mr, _rel65)
        _b65 = None
        try:
            _b65 = open(_p65, "rb").read()
            _t65 = _b65.decode("utf-8")
            if _old not in _t65:
                check("数字守卫注入锚点仍在（%s）" % _tag, False, "锚点丢失，注入无效")
                continue
            open(_p65, "wb").write(_t65.replace(_old, _new, 1).encode("utf-8"))
            _r65 = run([PY, _GATE])
            check("注入[%s] 门禁须报错——证明这条数字守卫有区分度（不是恒绿）" % _tag,
                  _r65.returncode != 0 and _kw in (_r65.stdout or ""), tail_line(_r65.stdout))
        except Exception as e:
            check("数字守卫注入（%s）" % _tag, False, repr(e))
        finally:
            if _b65 is not None:
                open(_p65, "wb").write(_b65)   # 无论成败按字节还原，正式文件全程只读（只动副本）

    # 16.2 收口：六组注入跑完，正式文件须哈希一字未变——不是"看注释说会还原"。
    # 这条本身也是守卫：日后若有人把某组注入改回原地写正式文件，它当场报红。
    _MH1 = {r: _fhash(r) for r in _MDOCS}
    _drift = [r for r in _MDOCS if _MH0[r] != _MH1[r]]
    check("副本注入未污染正式文件（4 份文档哈希前后一致，铁律 16.2）",
          not _drift, "漂移：%s" % (_drift or "无"))
    shutil.rmtree(_MROOT, ignore_errors=True)

    # --- 3.66 库外条文联网核对（v3.33.0：本地优先、联网补位）---
    print("\n[3.66] 库外条文联网核对（本地优先、联网补位）")
    try:
        ll = os.path.join(HERE, "legal-lookup.py")
        if not os.path.exists(ll):
            check("库外核对：脚本存在", False, "缺 scripts/legal-lookup.py")
        else:
            check("库外核对：脚本存在", True, "scripts/legal-lookup.py")

            # (a) 安全边界是**结构性的**，不是承诺性的：参数表里压根没有能放使用者文本的入口。
            #     这一条比"我们保证不发"硬得多——没有入口，就发不出去。
            #     判据落在 `--help`（**使用者实际看得到的那份**）而不是全文扫描：
            #     脚本正文里恰恰写着"本脚本没有 --ask、没有 --file"这句解释，
            #     全文扫会把这句自述当成违规（第一版正是这么误报的）。
            h = run([PY, ll, "--help"]).stdout or ""
            forbidden = [p for p in ("--ask", "--file", "--dir", "--text", "--doc")
                         if re.search(r"(?<![\w-])" + p + r"\b", h)]
            check("库外核对：--help 里没有可放使用者文本的参数（--ask/--file/--dir 一概不设）",
                  not forbidden, "出现: %s" % forbidden)

            # (b) --offline 必须明示降级、不发请求、退出码 1（不许假装核过）
            r = run([PY, ll, "--article", "民法典", "585", "--offline"])
            o = r.stdout or ""
            check("库外核对：--offline 明示降级、不假装核过（退出码 1 并指向本地检索）",
                  r.returncode == 1 and "未完成" in o and "没有发出任何网络请求" in o
                  and "legal-search.py" in o, head_lines(o))

            # (c) --list-laws 报「哪些法登记了源」，并直接给源组数（<2 组就不能双源交叉）
            r2 = run([PY, ll, "--list-laws"])
            o2 = r2.stdout or ""
            check("库外核对：--list-laws 列出已登记源的法并报源组数",
                  r2.returncode == 0 and "源组数" in o2 and "民法典" in o2, head_lines(o2))

            # (d) 库里没登记源的法：如实说抓不了，**不许瞎抓旁边的法**。
            #     不加 --offline 也不会联网——没有源就没有请求（这也正是该分支的判据）。
            r3 = run([PY, ll, "--article", "某某不存在的法", "1"])
            o3 = (r3.stdout or "") + (r3.stderr or "")
            check("库外核对：未登记源的法如实说抓不了，不瞎抓（退出码 1／2）",
                  r3.returncode in (1, 2) and ("未登记" in o3 or "无法解析" in o3), head_lines(o3))

            # (e) 旧开关不是被静默忽略，而是**明确拒绝并指路**——这才是「假开关」的根治
            r4 = run([PY, os.path.join(HERE, "legal-search.py"),
                      "--article", "民法典", "585", "--online"])
            check("法规检索：--online 已停用且明确拒绝（退出码 2 并指向 legal-lookup）",
                  r4.returncode == 2 and "已停用" in (r4.stderr or "")
                  and "legal-lookup" in (r4.stderr or ""), head_lines(r4.stderr or ""))
    except Exception as e:
        check("库外条文核对自检", False, repr(e))

    # --- 3.67 审查人署名（使用者自填 → 问满三次 → 兜底名，不阻断出件）---
    print("\n[3.67] 审查人署名")
    try:
        FB = "LAWYER"
        sp = os.path.join(work, "rv.json")
        json.dump({"name": "署名测试", "source": "contract",
                   "clauses": [{"loc": "第 1 条 示例", "risk": "低", "desc": "示例条款。",
                                "suggest": "示例建议。", "law": "民法典第五百零九条"}],
                   "summary": "审查人署名口径用例。"},
                  open(sp, "w", encoding="utf-8"), ensure_ascii=False)
        d1 = os.path.join(work, "rv-out1")
        r1 = run([PY, os.path.join(HERE, "make-docx.py"), sp, "--types", "report",
                  "--out", d1, "--ts", "20260101-0000"])
        fns1 = os.listdir(d1) if os.path.isdir(d1) else []
        check("审查人：未提供时按兜底署名出件（不中断、不报错退出）",
              r1.returncode == 0 and any(FB in f for f in fns1),
              "退出码=%s，产物=%s" % (r1.returncode, (fns1[:1] or ["无"])[0]))
        check("审查人：兜底不静默（终端须写明按兜底署名）",
              "兜底署名" in ((r1.stdout or "") + (r1.stderr or "")),
              "见终端输出")
        d2 = os.path.join(work, "rv-out2")
        r2 = run([PY, os.path.join(HERE, "make-docx.py"), sp, "--types", "report",
                  "--reviewer", "冒烟测试", "--out", d2, "--ts", "20260101-0000"])
        fns2 = os.listdir(d2) if os.path.isdir(d2) else []
        check("审查人：给了名字就用给的名字（不覆盖、不回落兜底）",
              r2.returncode == 0 and any("冒烟测试" in f for f in fns2)
              and not any(FB in f for f in fns2),
              "产物=%s" % ((fns2[:1] or ["无"])[0]))
    except Exception as e:
        check("审查人署名自检", False, repr(e))

    # --- 3.68 预读卡（brief.py：体量／结构／类型／降级——事实必须由脚本给）---
    print("\n[3.68] 预读卡")
    try:
        smp = os.path.join(os.path.dirname(HERE), "samples", "合同比对A版.docx")
        if os.path.exists(smp):
            b1 = run([PY, os.path.join(HERE, "brief.py"), smp])
            o1 = b1.stdout or ""
            check("预读卡：合同样例出卡（含体量事实，退出码 0）",
                  b1.returncode == 0 and "预读卡" in o1 and "总字符" in o1, head_lines(o1))
            check("预读卡：识别出条款骨架与疑似类型",
                  "条款级" in o1 and "合同" in o1, head_lines(o1))
            check("预读卡：短文不误报「未通读全文」",
                  "未通读全文" not in o1, "短文样例 631 字")
            # v3.47.17：页数进「体量」节（截图要求）——取属性所记，取不到就写未标注
            check("预读卡：体量节带页数（Word 按属性所记，不按字数估算）",
                  "| 页数 |" in o1 and "页（Word 属性所记" in o1 and "估算" not in o1,
                  "；".join([l for l in o1.splitlines() if "页数" in l][:1]))
        else:
            check("预读卡：样例缺失", False, smp)
        # 超长 → 必降级，且降级必须写在卡上（不是只在心里降级）
        lp = os.path.join(work, "brief-long.txt")
        with open(lp, "w", encoding="utf-8") as f:
            f.write("第一条 甲方应于约定期限内支付价款。\n" * 4000)
        b2 = run([PY, os.path.join(HERE, "brief.py"), lp])
        o2 = b2.stdout or ""
        check("预读卡：超阈值必降级并写明「未通读全文」",
              b2.returncode == 0 and "未通读全文" in o2, head_lines(o2))
        # 反向用例：特征词全放 2 万字之后——判型必须全篇扫，不许只扫开头窗口
        # （此前只扫前 2 万字，判决书词全在尾部时被判不出；v3.40.4 起全篇扫）
        tp = os.path.join(work, "brief-tailtype.txt")
        with open(tp, "w", encoding="utf-8") as f:
            f.write("双方应按照约定履行各自义务。\n" * 20000)
            f.write("\n本院认为，原告与被告的诉辩意见已经查明。判决如下：\n")
        b3 = run([PY, os.path.join(HERE, "brief.py"), tp])
        o3 = b3.stdout or ""
        check("预读卡：判型全篇扫——特征词只在 2 万字后仍命中",
              b3.returncode == 0 and "民事判决书" in o3, head_lines(o3))
        # 主题与主体（v3.41.0）：标题取正文标题、当事人取「角色：名称」——律师第一眼看这个
        try:
            from docx import Document as _DocP
            dp = os.path.join(work, "brief-parties.docx")
            _d = _DocP()
            _d.add_heading("技术服务合同", 0)
            _d.add_paragraph("甲方：晶云科技（广东）有限公司")
            _d.add_paragraph("乙方（受托方）：广州某某人力资源服务有限公司（以下简称“乙方”）")
            _d.add_paragraph("第一条 乙方为甲方提供技术服务。")
            _d.save(dp)
            b4 = run([PY, os.path.join(HERE, "brief.py"), dp])
            o4 = b4.stdout or ""
            check("预读卡：标题与当事人进卡（甲方／乙方，括号说明与「以下简称」须截掉）",
                  b4.returncode == 0 and "二、主题与主体" in o4
                  and "技术服务合同" in o4 and "晶云科技（广东）有限公司" in o4
                  and "广州某某人力资源服务有限公司" in o4 and "以下简称" not in o4,
                  head_lines(o4))
            # 当事人以两列表格列示——常见写法，段落正则扫不到，须走表格补盲
            dt = os.path.join(work, "brief-parties-table.docx")
            _t = _DocP()
            _t.add_heading("采购合同", 0)
            _tb = _t.add_table(rows=2, cols=2)
            _tb.cell(0, 0).text = "甲方"
            _tb.cell(0, 1).text = "某某科技有限公司"
            _tb.cell(1, 0).text = "乙方"
            _tb.cell(1, 1).text = "某某设备有限公司"
            _t.add_paragraph("第一条 甲方向乙方采购设备一批。")
            _t.save(dt)
            b5 = run([PY, os.path.join(HERE, "brief.py"), dt])
            o5 = b5.stdout or ""
            check("预读卡：当事人以表格列示也能抽出（两列表格补盲）",
                  b5.returncode == 0 and "某某科技有限公司" in o5
                  and "某某设备有限公司" in o5, head_lines(o5))
        except ImportError:
            # 项数守恒：跳过也要占位两条，不能因缺依赖少条目（快档 SKIP 的同一原则）
            check("预读卡：标题与当事人进卡（本机缺 python-docx，记跳过）", True, "SKIP")
            check("预读卡：当事人以表格列示也能抽出（本机缺 python-docx，记跳过）", True, "SKIP")
        # 文件痕迹与关键要素（v3.42.0）：修订／页数／金额／期限／空白／编号断裂／敏感信息计数
        try:
            from docx import Document as _DocQ
            from docx.oxml import OxmlElement as _El
            from docx.oxml.ns import qn as _qn
            dq = os.path.join(work, "brief-elements.docx")
            _q = _DocQ()
            _q.add_heading("技术服务合同", 0)
            _q.add_paragraph("甲方：晶云科技（广东）有限公司")
            _q.add_paragraph("乙方：广州某某人力资源服务有限公司")
            _q.add_paragraph("服务期自 2026 年 1 月 1 日起至 2026 年 12 月 31 日止。")
            _q.add_paragraph("服务费总计人民币 8,798 元。")
            _q.add_paragraph("签约日期：____年__月__日；签署地点：__________。")
            _q.add_paragraph("联系人手机 13800138000，账户 6222021234567890123。")
            _q.add_paragraph("第一条 定义")
            _q.add_paragraph("第二条 付款")
            _q.add_paragraph("第四条 违约")
            _p = _q.add_paragraph()
            _r = _p.add_run("乙方应于每月 5 日前提交进度报告。")
            _ins = _El("w:ins")
            _ins.set(_qn("w:id"), "901")
            _ins.set(_qn("w:author"), "张三")
            _p._p.append(_ins)
            _ins.append(_r._r)
            _p2 = _q.add_paragraph()
            _dr = _El("w:del")
            _dr.set(_qn("w:id"), "902")
            _rr = _El("w:r")
            _dt = _El("w:delText")
            _dt.text = "原年度报告义务"
            _rr.append(_dt)
            _dr.append(_rr)
            _p2._p.append(_dr)
            _q.save(dq)
            b6 = run([PY, os.path.join(HERE, "brief.py"), dq])
            o6 = b6.stdout or ""
            check("预读卡：修订痕迹进卡且声明「与定稿可能不同」（读到的正文≠任何人看到的定稿）",
                  b6.returncode == 0 and "修订痕迹" in o6 and "插入 1 处" in o6
                  and "与你看到的定稿可能不同" in o6, head_lines(o6))
            check("预读卡：关键要素一站抽到（金额／期限／空白待填／条款缺号）",
                  "疑似金额" in o6 and "¥8,798" in o6 and "2026年1月1日 至 2026年12月31日" in o6
                  and "空白待填" in o6 and "缺第 3 条" in o6, head_lines(o6))
            check("预读卡：敏感信息只报数量、不列原文（卡面会被转交，列原文＝二次泄露）",
                  "手机号 1" in o6 and "银行卡号 1" in o6
                  and "13800138000" not in o6 and "6222021234567890123" not in o6,
                  "手机／卡号数量在、原文不在")
        except ImportError:
            check("预读卡：修订痕迹进卡（本机缺 python-docx，记跳过）", True, "SKIP")
            check("预读卡：关键要素一站抽到（本机缺 python-docx，记跳过）", True, "SKIP")
            check("预读卡：敏感信息只报数量（本机缺 python-docx，记跳过）", True, "SKIP")
        # JSON 契约：下游（清单预填）要吃这份结构
        jp = os.path.join(work, "brief.json")
        run([PY, os.path.join(HERE, "brief.py"), lp, "--json", jp])
        dj = json.loads(open(jp, encoding="utf-8").read()) if os.path.exists(jp) else {}
        check("预读卡：--json 契约齐备（stats／sampled／coverage／type）",
              all(k in dj for k in ("stats", "sampled", "coverage", "type")),
              "键＝%s" % ", ".join(sorted(dj)[:6]))
    except Exception as e:
        check("预读卡自检", False, repr(e))

    # --- 3.69 摘要出域确认（先问能不能提交模型；拒绝后框架仍在，措辞不许写「不联网」）---
    print("\n[3.69] 摘要出域确认")
    try:
        # ① 摘要素材必须取脚本给的那份抽样文本——模型自己另截，就会把「读过一部分」当「读过全文」
        lp2 = os.path.join(work, "brief-summary.txt")
        with open(lp2, "w", encoding="utf-8") as f:
            f.write("第一条 甲方应于约定期限内支付价款。\n" * 4000)
        jp2 = os.path.join(work, "brief-summary.json")
        run([PY, os.path.join(HERE, "brief.py"), lp2, "--json", jp2])
        dj2 = json.loads(open(jp2, encoding="utf-8").read()) if os.path.exists(jp2) else {}
        bt = dj2.get("brief_text") or ""
        check("摘要：素材取脚本 brief_text，超长件已标注中段未纳入",
              bool(bt) and "未纳入预读" in bt, "brief_text %d 字" % len(bt))

        sk = open(os.path.join(os.path.dirname(HERE), "SKILL.md"), encoding="utf-8").read()
        check("摘要：卡面第八节在（拒绝时不留白，有地方写未生成）",
              "| 八、摘要 |" in sk, "卡面八节")
        check("摘要：三种落位齐（出／不出但照审／连正文也不提交）",
              all(x in sk for x in ("未生成：你选择不出摘要",
                                    "未生成：涉密件未提交模型",
                                    "连正文也不提交")),
              "三档落位文案")
        check("摘要：措辞口径在（说「提交模型」，不说「联网」）",
              "一律说「提交模型」" in sk, "措辞写死")

        # ② 整体概要的前提：素材按章分块、中段如实标注——否则模型要据没读到的内容编
        lp3 = os.path.join(work, "brief-chapters.txt")
        with open(lp3, "w", encoding="utf-8") as f:
            for ci in range(1, 5):
                f.write("第%s章 测试章%d\n" % ("一二三四"[ci - 1], ci))
                f.write("本章约定双方的权利义务与履行安排。" * 60 + "\n")
        jp3 = os.path.join(work, "brief-chapters.json")
        r3 = run([PY, os.path.join(HERE, "brief.py"), lp3, "--json", jp3])
        dj3 = json.loads(open(jp3, encoding="utf-8").read()) if os.path.exists(jp3) else {}
        chs3 = dj3.get("chapters") or []
        bt3 = dj3.get("brief_text") or ""
        check("摘要：素材按章分块（chapters 与块头一一对应）",
              len(chs3) == 4 and bt3.count("【") == 4,
              "章数 %d、块头 %d" % (len(chs3), bt3.count("【")))
        check("摘要：卡面八节落到脚本输出（模型直接转 stdout 也不停在第七节）",
              "**八、摘要**" in (r3.stdout or ""), "brief.py stdout")

        # ③ 单章超长件不许谎称「全文」——截断就要写截断，写「全文」就是把没读的说成读了
        lp4 = os.path.join(work, "brief-long-one.txt")
        with open(lp4, "w", encoding="utf-8") as f:
            f.write("第一条 甲方应于约定期限内支付价款。\n" * 3000)
        jp4 = os.path.join(work, "brief-long-one.json")
        run([PY, os.path.join(HERE, "brief.py"), lp4, "--json", jp4])
        dj4 = json.loads(open(jp4, encoding="utf-8").read()) if os.path.exists(jp4) else {}
        heads4 = [l for l in (dj4.get("brief_text") or "").splitlines() if l.startswith("【")]
        check("摘要：单章超长件如实标截断（不谎称「全文」）",
              bool(heads4) and all("未纳入预读" in h for h in heads4),
              heads4[0] if heads4 else "无块头")
    except Exception as e:
        check("摘要出域确认自检", False, repr(e))

    # --- 3.70 冒烟项数守卫（H-26：半刷新态不误伤，文档写错仍必拦）---
    print("\n[3.70] 冒烟项数守卫（半刷新态）")
    _tmp7 = None
    try:
        import tempfile as _tf7, shutil as _sh7, hashlib as _hl7, re as _re7
        _root7 = os.path.dirname(HERE)
        _tmp7 = _tf7.mkdtemp(prefix="dcr-ledger-h26-")
        _dst7 = os.path.join(_tmp7, "doc-compliance-review")
        _sh7.copytree(_root7, _dst7,
                      ignore=_sh7.ignore_patterns("__pycache__", "*.pyc", ".git", "_发布包"))
        # 真实项数取**文档口径**（门禁已保证它与源码一致），不取台账的 total：
        # 台账自己可能正处于半刷新态（本项就是在造这种态），拿它当基准会把测试自己带沟里。
        _rd7 = os.path.join(_dst7, "README.md")
        _bak7 = open(_rd7, encoding="utf-8").read()
        _real7 = None
        for _ln7 in _bak7.splitlines():
            if "冒烟" in _ln7:
                _m7 = _re7.search(r"(\d{3})\s*\**\s*项", _ln7)
                if _m7:
                    _real7 = int(_m7.group(1))
                    break
        _sig7 = _hl7.sha256(
            open(os.path.join(_dst7, "scripts", "smoke-test.py"), "rb").read()).hexdigest()
        _lp7 = os.path.join(_dst7, "core", "_smoke-baseline.json")
        if not os.path.exists(_lp7):
            # 分发形态不带台账（运行侧生成物不随包）：现场造一份，**不 skip**——
            # 两档都真验，才拦得住「只在开发源绿、装机侧没验过」的老毛病。
            with open(_lp7, "w", encoding="utf-8") as _f7:
                json.dump({"mode": "fast", "total": _real7,
                           "total_full": _real7, "total_fast": _real7,
                           "sig_full": _sig7, "sig_fast": _sig7, "failed": 0},
                          _f7, ensure_ascii=False, indent=2)
        _d7 = json.loads(open(_lp7, encoding="utf-8").read())
        if _real7 is None:
            _real7 = _d7.get("total")
        # 造一份「刚改完文档、只跑过快速档」的半刷新台账：total 与另一档还是旧值
        _d7.update({"total": 1, "total_full": 1, "total_fast": _real7,
                    "mode": "fast", "sig_fast": _sig7,
                    "sig_full": "0" * 64, "failed": 0})
        open(_lp7, "w", encoding="utf-8").write(json.dumps(_d7, ensure_ascii=False, indent=2))
        _r7 = run([PY, os.path.join(_dst7, "scripts", "check.py")])
        check("H-26：半刷新态（旧 total／新一档）跑 check.py 须 0 错——首跑假红不再复现",
              _r7.returncode == 0,
              tail_line((_r7.stdout or "") + (_r7.stderr or "")))
        # 反向：文档项数写错，守卫必须仍拦——修的是误伤，不是把校验关掉
        open(_rd7, "w", encoding="utf-8").write(
            _bak7.replace("%d 项" % _real7, "999 项", 1))
        _r8 = run([PY, os.path.join(_dst7, "scripts", "check.py")])
        check("H-26：文档项数写错仍须拦（守卫力不减）",
              _r8.returncode != 0 and "冒烟项数失准" in ((_r8.stdout or "") + (_r8.stderr or "")),
              tail_line((_r8.stdout or "") + (_r8.stderr or "")))
    except Exception as e:
        check("H-26 冒烟项数守卫自检", False, repr(e))
    finally:
        if _tmp7:
            import shutil as _sh8
            _sh8.rmtree(_tmp7, ignore_errors=True)

    # --- 3.71 交互双模式（逐条／一次答完：模式问、默认、三次兜底、切换、提示行、冒号速记）---
    print("\n[3.71] 交互双模式")
    try:
        # 读合并体（入口＋完整规范）：二十六节快审、红字口径等已搬进完整规范。
        _sm = _read_skill_full(os.path.join(os.path.dirname(HERE), "SKILL.md"))
        _i0 = _sm.find("**1.0.3 开场清单")
        _i1 = _sm.find("**1.0.4 提问总纲")
        _seg = _sm[_i0:_i1] if (_i0 >= 0 and _i1 > _i0) else ""
        check("交互模式问在（先于清单 11 题、占独立流水号 Qn）",
              "第一问 · 交互模式" in _seg and "占独立流水号 Qn" in _seg,
              "1.0.3 缺模式问段落")
        check("模式 1 逐条为默认、模式 2 一次答完为备选（默认不许写反）",
              "模式 1 · 逐条询问（默认）" in _seg and "模式 2 · 一次答完" in _seg
              and "我一次答完（默认" not in _seg,
              "两模式定义或默认方向不对")
        check("三次不答→模式 1 兜底在（不答就永远等下去违背收口口径）",
              "问满三次不答 → 按模式 1" in _seg,
              "缺三次兜底")
        check("随时可切换＋已答项保留（写死）",
              "随时可切换（写死）" in _seg and "已答项" in _seg,
              "缺切换口径")
        check("提示行双模板在（两模式各一行，省略即执行走样）",
              "〔当前：模式1 逐条｜发「模式2」改为一次答完〕" in _seg
              and "〔当前：模式2 一次答完｜发「模式1」改为逐条问〕" in _seg,
              "缺提示行模板")
        check("冒号速记格式在（题号:答案、没写按默认、回显解析）",
              "题号:答案" in _seg and "没写的题一律按默认值执行" in _seg
              and "回显是展示不是提问" in _seg,
              "缺冒号速记口径")
        check("流水号映射已整体后移（模式问 Qn、清单 Qn+1…Qn+11、续号 Qn+12，旧映射无残留）",
              "Qn+1…Qn+11" in _seg and "Qn+12" in _seg and "题号 k ＝ Qn+k" in _seg
              and "Qn…Qn+10" not in _seg and "题号 4 ＝ Qn+3" not in _seg,
              "映射未同步，下一版会重号")
        check("门禁守卫 check_interaction_mode 已注册",
              "check_interaction_mode" in open(os.path.join(HERE, "check.py"), encoding="utf-8").read()
              and "check_interaction_mode()" in open(os.path.join(HERE, "check.py"), encoding="utf-8").read(),
              "守卫缺或未注册")
        # v3.47.13：修订基线口径固化（选项 A/B/C、默认 C、无修订不问），
        # 治的是运行时现场把第 11 题写成「甲/乙/丙」中文序号的真缺陷。
        _ck = open(os.path.join(HERE, "check.py"), encoding="utf-8").read()
        check("修订基线口径固化在 1.0.3（ABC 三选项＋默认 C＋无修订不问）",
              all(t in _seg for t in ("修订基线", "A 全部接受后再审", "B 全部拒绝后再审",
                                      "C 按当前读法审", "未指定按 C", "无未接受修订则此项不出现")),
              "第 11 题修订基线口径缺项")
        check("选项号禁用中文序号的禁令写进 1.0.4",
              "选项号禁用中文序号" in _sm and "不得用甲乙丙" in _sm,
              "缺中文序号禁令，现场追问会重犯")
        check("门禁守卫 check_revision_baseline 已注册",
              "def check_revision_baseline" in _ck and "check_revision_baseline()" in _ck,
              "守卫缺或未注册")
        # v3.47.14：非正文提示红字口径固化（截图那段落点＋正文不刷红边界＋提示语固定句）。
        _mk = open(os.path.join(HERE, "make-docx.py"), encoding="utf-8").read()
        check("非正文提示红字口径写进 SKILL.md",
              "非正文提示性文字一律红字" in _sm
              and "起草说明与免责" in _sm
              and "仅为提示语，正式版须删除本段提示语！" in _sm
              and "正文条款、合同原文、审查意见本身保持原色" in _sm,
              "红字口径/提示语固定句/正文不刷红边界缺项")
        check("paint_notice_red 实现在且挂到保存前",
              "def paint_notice_red(" in _mk and "paint_notice_red(docobj)" in _mk,
              "红字实现缺或未挂到保存前")
        check("门禁守卫 check_notice_red 已注册",
              "def check_notice_red" in _ck and "check_notice_red()" in _ck,
              "红字守卫缺或未注册")
        # v3.47.15：保真修订引擎归集＋三道审计闸＋硬阻断（未改动内容零修订）。
        _eng = open(os.path.join(HERE, "revision-engine.py"), encoding="utf-8").read()
        check("保真修订引擎三道审计闸在（元语混入/恒等/拒绝全部==原稿）",
              "def meta_leak_violations(" in _eng and "META_LEAK_MARKS" in _eng
              and "def ops_identity_ok(" in _eng
              and "def verify_trackchanges(" in _eng and "def reject_all_text(" in _eng,
              "引擎审计闸缺项")
        check("make-docx 挂三道闸且硬阻断退码 2",
              "meta_leak_violations(spec)" in _mk and "ops_identity_ok(" in _mk
              and "verify_trackchanges(paras, snaps)" in _mk and "sys.exit(2)" in _mk,
              "审计闸挂点缺项")
        check("门禁守卫 check_revision_engine 已注册",
              "def check_revision_engine" in _ck and "check_revision_engine()" in _ck,
              "守卫缺或未注册")

        # 快速审查合同（第二十六节）＋ 快速阅读（第二十七节）：能力在、口径在、入口在
        check("SKILL.md 第二十六节「快速审查合同」在",
              "## 二十六、快速审查合同" in _sm, "正文缺快审章节")
        check("快审口径：唯一一问立场 ＋ 固定署名 LAWYER ＋ 仅私有库 ＋ 不做脱敏",
              all(k in _sm for k in ("唯一一问", "LAWYER", "仅私有库", "不做脱敏"))
              and "ASKLAWYER" not in _sm,
              "快审固定参数缺项或旧署名 ASKLAWYER 回潮——缺一项就会退化成「问得更少的完整审查」")
        check("快审交付物固定 修订版＋MD（--types tracked --formats docx,md）",
              "--types tracked" in _sm and "docx,md" in _sm, "交付物口径缺")
        check("快审红线：不走保真捷径（不放宽三道闸）",
              "不走保真捷径" in _sm, "缺「快审不放宽保真」红线")
        check("0.5 菜单含 X（快速审查合同）与 Y（快速阅读文档）两项、无技能体检项",
              "X. 快速审查合同" in _sm and "Y. 快速阅读文档" in _sm
              and "技能体检" not in _sm and "selfcheck.py" not in _sm,
              "菜单缺快审或快读入口，或体检残留")
        check("门禁守卫 check_quick_review / check_quick_read 已注册",
              "def check_quick_review" in _ck and "check_quick_review()" in _ck
              and "def check_quick_read" in _ck and "check_quick_read()" in _ck
              and "check_selfcheck" not in _ck,
              "守卫缺或未注册，或体检守卫未清除")
    except Exception as e:
        check("交互双模式自检", False, repr(e))

    # --- 3.72 修订痕迹拟真（时间轴）---
    print("\n[3.72] 修订痕迹拟真（时间轴）")
    try:
        from docx import Document as _HDoc
        from docx.oxml import OxmlElement as _HOE
        from docx.oxml.ns import qn as _hqn
        import zipfile as _hzf
        hp = os.path.join(work, "humanize-src.docx")
        _h = _HDoc()
        _h.add_heading("技术服务合同", 0)
        for _i in range(1, 9):
            _p = _h.add_paragraph("第%s条 乙方应于收到款项后五个工作日内交付成果并完成验收。"
                                  % "一二三四五六七八"[_i - 1])
            _ins = _HOE("w:ins")
            _ins.set(_hqn("w:id"), str(900 + _i))
            _ins.set(_hqn("w:author"), "张三")
            _ins.set(_hqn("w:date"), "2026-11-27T02:00:00Z")   # 8 条全同一秒＝待修的破绽
            _r = _HOE("w:r"); _t = _HOE("w:t")
            _t.text = "；逾期交付的，按日万分之五支付违约金"
            _r.append(_t); _ins.append(_r); _p._p.append(_ins)
        # 挂一条真批注：python-docx 的 add_comment 不接受 date，写的是当前时刻——
        # 不接管这一处，修订时间拉长后批注会孤零零留在「生成那一秒」。
        _first = _h.paragraphs[1]
        if _first.runs:
            _h.add_comment(_first.runs[0], text="建议明确验收标准与不合格的处理方式",
                           author="张三", initials="ZS")
        _h.save(hp)

        ho = os.path.join(work, "humanize-out.docx")
        hb = run([PY, os.path.join(HERE, "rev-humanize.py"), hp, "-o", ho,
                  "--start", "2026-11-27 09:00", "--seed", "7"])
        _ho_out = hb.stdout or ""
        check("拟真：可执行并报出时间轴（退出码 0）",
              hb.returncode == 0 and "时间轴" in _ho_out and "首读" in _ho_out,
              head_lines(_ho_out))

        _z = _hzf.ZipFile(ho)
        _dts = re.findall(r'w:date="([^"]+)"', _z.read("word/document.xml").decode())
        check("拟真：每条修订时间各不相同（不再是同一秒）",
              len(_dts) == 8 and len(set(_dts)) == 8,
              "%d 条／%d 个唯一值" % (len(_dts), len(set(_dts))))
        check("拟真：时间单调递增（不许倒流）", _dts == sorted(_dts),
              "首 %s 末 %s" % (_dts[0] if _dts else "?", _dts[-1] if _dts else "?"))
        check("拟真：末条不早于首条且跨度非零（有节奏，不是同一刻）",
              len(_dts) >= 2 and _dts[0] < _dts[-1],
              "%s → %s" % (_dts[0], _dts[-1]))
        _core = _z.read("docProps/core.xml").decode()
        _app = _z.read("docProps/app.xml").decode()
        check("拟真：created 已脱离 python-docx 模板值 2013-12-23",
              "2013-12-23" not in _core,
              (re.findall(r"<dcterms:created[^>]*>([^<]+)<", _core) or ["?"])[0])
        check("拟真：TotalTime 与 Words 已按正文实算（不再是 0）",
              re.search(r'<TotalTime>0</TotalTime>', _app) is None
              and re.search(r'<Words>0</Words>', _app) is None,
              "TotalTime=%s Words=%s" % (re.findall(r"<TotalTime>([^<]*)<", _app)[0],
                                         re.findall(r"<Words>([^<]*)<", _app)[0]))
        if "word/comments.xml" in _z.namelist():
            _cts = re.findall(r'w:date="([^"]+)"',
                              _z.read("word/comments.xml").decode())
            # 判据：批注落在本次审阅的钟面窗口内（09:00–09:30），
            # 而不是「现在」（脚本跑起来的那一刻）。批注锚在第一段，
            # 早于第二段的首条修订是正常的，不能拿它跟首条修订比先后。
            _ok_c = False
            for _c in _cts:
                try:
                    _dt = (datetime.datetime.strptime(_c, "%Y-%m-%dT%H:%M:%SZ")
                           + datetime.timedelta(hours=8))
                except ValueError:
                    continue
                if _dt.strftime("%Y-%m-%d %H") in ("2026-11-27 09",):
                    _ok_c = True
            check("拟真：批注时间并入同一条时间轴（未留在生成那一秒）",
                  bool(_cts) and _ok_c, "批注 %s" % (_cts[:2],))
        else:
            check("拟真：批注文件缺失——用例前提不成立", False, "应生成 comments.xml")
        _z.close()

        cb = run([PY, os.path.join(HERE, "rev-humanize.py"), ho, "--compare", hp])
        check("拟真：正文逐字未变（含已删文字）——拟真层不许动内容",
              cb.returncode == 0 and "逐字相同" in (cb.stdout or ""),
              head_lines(cb.stdout))

        _plain = os.path.join(os.path.dirname(HERE), "samples", "合同比对A版.docx")
        if os.path.exists(_plain):
            nb = run([PY, os.path.join(HERE, "rev-humanize.py"), _plain])
            check("拟真：无修订痕迹的文件明确拒绝（退出码 1，不假装处理过）",
                  nb.returncode == 1, "退出码 %s" % nb.returncode)

        _mk = open(os.path.join(HERE, "make-docx.py"), encoding="utf-8").read()
        check("拟真：make-docx 默认开、且有 --no-humanize 可关",
              "HUMANIZE = True" in _mk and "--no-humanize" in _mk
              and 't in ("tracked", "reportc")' in _mk,
              "默认开＋--no-humanize＋仅修订/批注版")
        check("拟真：以文件名产出时刻为终点（末条修订须早于文件命名时间）",
              "ts_clock()" in _mk and "end=ts_clock()" in _mk,
              "end=ts_clock() 已锚定文件名产出时刻")
    except ImportError:
        check("拟真：本机缺 python-docx，记跳过", True, "SKIP")
    except Exception as e:                                     # noqa: BLE001
        check("修订痕迹拟真自检", False, repr(e))

    # --- 3.73 口径归纳入库闸门（v3.47.3：未确认不写，六道闸门 + 反向注入）---
    print("\n[3.73] 口径归纳入库闸门（preview 不写库 / 六道拒绝 / TOCTOU / 注入）")
    # v3.47.12：原实现两处写死 r"令牌：(/[^\s]+)"，只认 POSIX 绝对路径；Windows 下
    # rules-mine.py 打印 `令牌：C:/Users/...`，正则不中 → _tokp 为空 → 8 项连锁假红。
    # 改为抓任意非空白串，再由 _tok_in_mined() 用 commonpath 判断是否落在隔离目录。
    def _tok_path(out):
        m = re.search(r"令牌：(\S+)", out or "")
        return m.group(1) if m else ""

    def _tok_in_mined(path, root=None):
        # root 可显式传入：本组用例在 3.73 段设置 DCR_MINED_DIR 之前就要验证归属判定，
        # 而后面归纳闸门用例自己会设置／清理该环境变量，两者不能互相污染。
        root = os.path.abspath(os.path.normcase(
            root or os.environ.get("DCR_MINED_DIR", "")))
        try:
            p = os.path.abspath(os.path.normcase(path))
            return bool(root) and os.path.commonpath([p, root]) == root
        except (ValueError, TypeError):
            return False

    check("令牌路径提取：POSIX 绝对路径（旧行为不回退）",
          _tok_path("令牌：/tmp/dcr/tokens/t.json") == "/tmp/dcr/tokens/t.json",
          "POSIX 路径抓不到")
    check("令牌路径提取：Windows 盘符路径（v3.47.12 修）",
          _tok_path("令牌：C:/Users/ADME/.dcr-mined/tokens/t.json")
          == "C:/Users/ADME/.dcr-mined/tokens/t.json",
          "Windows 盘符路径抓不到——归纳闸门 8 项会连锁假红")
    _probe_root = os.path.join(tempfile.gettempdir(), "dcr-tok-probe")
    check("令牌路径归属：盘符路径按 commonpath 判隔离目录（大小写不敏感）",
          _tok_in_mined(os.path.join(_probe_root, "tokens", "t.json"), _probe_root)
          and not _tok_in_mined(os.path.join(_probe_root + "-other", "t.json"), _probe_root),
          "隔离目录判定不稳")
    try:
        import tempfile as _tf
        _rm = _tf.mkdtemp(prefix="dcr-rmine-")
        os.environ["DCR_MINED_DIR"] = os.path.join(_rm, "mined")
        # 用一份临时技能副本跑 rules-mine.py，避免污染正式 private/；
        # 复制脚本与 version.json 即可（脚本只依赖这两处）。
        _rmskill = os.path.join(_rm, "skill")
        os.makedirs(os.path.join(_rmskill, "scripts"), exist_ok=True)
        for _f in ("rules-mine.py",):
            shutil.copy2(os.path.join(HERE, _f), os.path.join(_rmskill, "scripts", _f))
        shutil.copy2(os.path.join(os.path.dirname(HERE), "version.json"),
                     os.path.join(_rmskill, "version.json"))
        _rmpy = os.path.join(_rmskill, "scripts", "rules-mine.py")

        _cand = os.path.join(_rm, "cand.json")
        json.dump([
            {"type": "预付上限", "trigger": "小额技术服务合同预付款", "severity": "★★",
             "position": "预付款不超过合同总价30%", "wording": "预付款为总价30%",
             "source": "用户原话：预付别超三成"},
            {"type": "指定管辖", "trigger": "争议解决管辖法院", "severity": "★★★",
             "position": "管辖须为我方所在地法院", "wording": "由甲方所在地法院管辖",
             "source": "用户原话：管辖必须我方所在地"},
        ], open(_cand, "w", encoding="utf-8"), ensure_ascii=False)

        # (a) preview 出卡、带会话码与确认码、且绝不建 private/
        _pv = run([PY, _rmpy, "preview", "--cand", _cand])
        _pvo = _pv.stdout or ""
        _ms = re.search(r"会话码\s*([0-9A-F]{6})", _pvo)
        _tok = _tok_path(_pvo)
        _tokp = _tok or ""
        check("归纳闸门：preview 出建议卡（会话码＋确认码 A/B）",
              _pv.returncode == 0 and bool(_ms) and "A [" in _pvo and "B [" in _pvo,
              head_lines(_pvo))
        check("归纳闸门：preview 不建 private/（未确认不落盘）",
              not os.path.exists(os.path.join(_rmskill, "private")), "private/ 不存在")
        check("归纳闸门：preview 令牌落隔离目录（不在 private 内）",
              bool(_tokp) and _tok_in_mined(_tokp),
              _tokp or "无令牌")
        _sess = _ms.group(1) if _ms else ""

        # (b) 五道拒绝：任一条不满足都不写库
        _deny = [
            ("无令牌", ["--token", "", "--confirm", "入库 %s 全" % _sess], "无令牌"),
            ("无会话码", ["--token", _tokp, "--confirm", "入库 全", "--pick", "全"], "未含会话码"),
            ("无同意词", ["--token", _tokp, "--confirm", "%s AB" % _sess, "--pick", "AB"], "无同意词"),
            ("空选", ["--token", _tokp, "--confirm", "入库 %s" % _sess, "--pick", ""], "未选任何确认码"),
            ("确认码不符", ["--token", _tokp, "--confirm", "入库 %s B" % _sess, "--pick", "A"], "未含所选确认码"),
        ]
        for _tag, _extra, _kw in _deny:
            _r = run([PY, _rmpy, "commit"] + _extra)
            check("归纳闸门：%s → 拒写" % _tag,
                  _r.returncode == 3 and _kw in (_r.stdout or ""),
                  tail_line(_r.stdout))
        check("归纳闸门：五道拒绝后 private/ 仍不存在",
              not os.path.exists(os.path.join(_rmskill, "private")), "private/ 不存在")

        # (c) 正常写入：仅确认 A 一条 → 只写 PR-01，审计留痕记原话
        _cm = run([PY, _rmpy, "commit", "--token", _tokp,
                   "--confirm", "入库 %s A" % _sess, "--pick", "A"])
        _rules = os.path.join(_rmskill, "private", "rules.md")
        _rt = open(_rules, encoding="utf-8").read() if os.path.exists(_rules) else ""
        check("归纳闸门：确认 A → 写入 PR-01 且仅 1 条生效规则",
              _cm.returncode == 0 and "| PR-01 |" in _rt
              and len(re.findall(r"\| PR-\d+ \|", _rt)) == 1,
              tail_line(_cm.stdout))
        _aud = os.path.join(os.environ["DCR_MINED_DIR"], "audit.jsonl")
        _al = open(_aud, encoding="utf-8").read() if os.path.exists(_aud) else ""
        check("归纳闸门：审计留痕逐字记下确认原话",
              ("入库 %s A" % _sess) in _al, "审计含原话")

        # (d) TOCTOU：预览后改动 rules.md → commit 须拒
        _pv2 = run([PY, _rmpy, "preview", "--cand", _cand])
        _tok2 = _tok_path(_pv2.stdout or "")
        _sess2 = re.search(r"会话码\s*([0-9A-F]{6})", _pv2.stdout or "")
        if _tok2 and _sess2:
            with open(_rules, "a", encoding="utf-8") as _f:
                _f.write("<!-- 事后改动 -->\n")
            _r3 = run([PY, _rmpy, "commit", "--token", _tok2,
                       "--confirm", "入库 %s B" % _sess2.group(1), "--pick", "B"])
            check("归纳闸门：预览后库被改 → TOCTOU 拒写",
                  _r3.returncode == 3 and "预览后" in (_r3.stdout or ""),
                  tail_line(_r3.stdout))
        else:
            check("归纳闸门：TOCTOU 用例令牌可取", False, "二次 preview 失败")

        # (e) 反向注入：拆掉 SKILL 铁律文案 → check.py 须报错（守卫有区分度）
        #     自建完整副本（_mr 已在 3.66 段末清理，不能复用）。
        _mr73 = os.path.join(_rm, "gate-mirror")
        shutil.copytree(os.path.dirname(HERE), _mr73,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))
        _skp = os.path.join(_mr73, "SKILL.md")
        # 入口瘦身后「归纳 ≠ 入库」铁律已搬到 references/full-spec.md，锚点在哪改哪。
        if "归纳 ≠ 入库" not in open(_skp, encoding="utf-8").read():
            _skp = os.path.join(_mr73, "references", "full-spec.md")
        _skb = open(_skp, "rb").read()
        try:
            _skt = _skb.decode("utf-8")
            if "归纳 ≠ 入库" in _skt:
                open(_skp, "wb").write(_skt.replace("归纳 ≠ 入库", "归纳即入库").encode("utf-8"))
                _gi = run([PY, os.path.join(_mr73, "scripts", "check.py")])
                check("注入[删「未确认不写」铁律] 门禁须报错——守卫有区分度（恒绿即失效）",
                      _gi.returncode != 0 and "未确认不写" in (_gi.stdout or ""),
                      tail_line(_gi.stdout))
            else:
                check("注入锚点仍在（归纳 ≠ 入库）", False, "锚点丢失")
        finally:
            open(_skp, "wb").write(_skb)
        os.environ.pop("DCR_MINED_DIR", None)
    except Exception as e:                                     # noqa: BLE001
        check("口径归纳入库闸门自检", False, repr(e))
        os.environ.pop("DCR_MINED_DIR", None)

    # 私有库计数口径（v3.47.12）：v3.47.11 前按「行内含 PR-\d+」计数，
    # 变更记录与落点表提及 PR-01 也被算作规则——1 条报成 4 条（使用者体检 §4.4）。
    # 现在只认表格首列 ID；这里直接拿 check.py 的真函数验，不用看提示行猜。
    try:
        # 注意：主流程的 `m` 早已被 re.search 覆盖成 Match 对象，这里另起一个模块名加载真 check.py。
        import importlib.util as _ilu_priv
        _sp_priv = _ilu_priv.spec_from_file_location(
            "_priv_count_probe", os.path.join(HERE, "check.py"))
        _mod_priv = _ilu_priv.module_from_spec(_sp_priv)
        _sp_priv.loader.exec_module(_mod_priv)
        _cnt = _mod_priv._private_rule_rows(
            "# 私有库\n\n| ID | 触发条件 | 评级 |\n|---|---|---|\n"
            "| PR-01 | 管辖约定 | ★★ |\n"
            "| 2026-11-30 | PR-01 首次录入 | — |\n"
            "| 落点表 A | 见 PR-01 的适用合同 | — |\n")
        check("私有库计数只认首列 ID（变更记录/落点表提及不误计）",
              len(_cnt) == 1, "实计 %d 条（应为 1）" % len(_cnt))
    except Exception as e:                                     # noqa: BLE001
        check("私有库计数口径自检", False, repr(e))

    # --- 3.74 脚本名分对照表守卫（引擎复盘：37 脚本全覆盖 + 反向注入）---
    print("\n[3.74] 脚本名分对照表（ROSTER 覆盖 / 引擎号咬合 / E2 计数 / 注入）")
    try:
        import tempfile as _tf
        _rbase = _tf.mkdtemp(prefix="dcr-roster-")
        _rskill = os.path.join(_rbase, "skill")
        shutil.copytree(os.path.dirname(HERE), _rskill)
        _rgate = os.path.join(_rskill, "scripts", "check.py")
        _rrost = os.path.join(_rskill, "scripts", "ROSTER.md")
        _rsec = os.path.join(_rskill, "SECURITY.md")
        _rb = open(_rrost, "rb").read()
        _sb = open(_rsec, "rb").read()

        # (a) 正向：完整副本门禁须绿（名分守卫不误报）
        _rp = run([PY, _rgate])
        check("名分守卫：完整 ROSTER 门禁绿（不误报）",
              _rp.returncode == 0, tail_line(_rp.stdout))

        # (b) 反向注入 1：删掉一个脚本名 → 漏记须报错
        try:
            _t = _rb.decode("utf-8").replace("`sample-baseline.py`", "`xx-gone.py`", 1)
            open(_rrost, "wb").write(_t.encode("utf-8"))
            _r1 = run([PY, _rgate])
            check("注入[删 ROSTER 脚本名] 门禁须报错——覆盖守卫有区分度",
                  _r1.returncode != 0 and "漏记脚本" in (_r1.stdout or ""),
                  tail_line(_r1.stdout))
        finally:
            open(_rrost, "wb").write(_rb)

        # (c) 反向注入 2：引擎号改成 21（幽灵引擎）→ 须报错
        try:
            _t = _rb.decode("utf-8").replace("| `structure.py` | 3 |", "| `structure.py` | 21 |", 1)
            open(_rrost, "wb").write(_t.encode("utf-8"))
            _r2 = run([PY, _rgate])
            check("注入[幽灵引擎号 21] 门禁须报错——引擎号咬合有区分度",
                  _r2.returncode != 0 and "引擎号超出" in (_r2.stdout or ""),
                  tail_line(_r2.stdout))
        finally:
            open(_rrost, "wb").write(_rb)

        # (d) 反向注入 3：SECURITY 的 E2 改回 2 → 计数须报错
        try:
            _t = _sb.decode("utf-8").replace("E2 不联网就用不成 3 个", "E2 不联网就用不成 2 个", 1)
            open(_rsec, "wb").write(_t.encode("utf-8"))
            _r3 = run([PY, _rgate])
            check("注入[E2 计数改错] 门禁须报错——档位计数咬合有区分度",
                  _r3.returncode != 0 and "E2 档位声明" in (_r3.stdout or ""),
                  tail_line(_r3.stdout))
        finally:
            open(_rsec, "wb").write(_sb)
        shutil.rmtree(_rbase, ignore_errors=True)
    except Exception as e:                                     # noqa: BLE001
        check("名分守卫自检", False, repr(e))

    # --- 3.75 description 六词守卫（新增能力触发词纳入必含清单 + 反向注入）---
    print("\n[3.75] description 能力触发词守卫（六词纳入必含清单 / 反向注入）")
    try:
        import tempfile as _tf
        _g = _tf.mkdtemp(prefix="dcr-trigger-")
        _gskill = os.path.join(_g, "skill")
        shutil.copytree(os.path.dirname(HERE), _gskill)
        _ggate = os.path.join(_gskill, "scripts", "check.py")
        _gsk = os.path.join(_gskill, "SKILL.md")
        _gb = open(_gsk, "rb").read()
        _tb = _gb.decode("utf-8")
        _SIX = ["归纳", "沉淀", "口径", "拟真", "去AI味", "预读"]

        def _drop_desc_words(text, words):
            # 只从 description 那一行删掉指定词的所有出现，其余正文不动。
            lines = text.split("\n")
            for i, ln in enumerate(lines):
                if ln.startswith("description:"):
                    for _w in words:
                        ln = ln.replace(_w, "")
                    lines[i] = ln
                    return "\n".join(lines)
            return text

        # (a) 正向：完整副本门禁须绿（六词加进 MUST 后不误报）
        _gp = run([PY, _ggate])
        check("六词守卫：完整副本门禁绿（纳入必含清单不误报）",
              _gp.returncode == 0, tail_line(_gp.stdout))

        # (b) 反向注入 1：六词全删 → 须报错且六词全被点名（证明六个都在 MUST 里）
        try:
            open(_gsk, "wb").write(_drop_desc_words(_tb, _SIX).encode("utf-8"))
            _r1 = run([PY, _ggate])
            _o1 = (_r1.stdout or "") + (_r1.stderr or "")
            _named = [w for w in _SIX if w in _o1]
            check("注入[description 删六词] 门禁须六词全点名（纳入必含清单有区分度）",
                  _r1.returncode != 0 and len(_named) == 6,
                  "点名 %d/6：%s | %s" % (len(_named), "、".join(_named), tail_line(_o1)))
        finally:
            open(_gsk, "wb").write(_gb)

        # (c) 反向注入 2：只删「拟真」→ 须点名拟真（单词粒度，非笼统报错）
        try:
            open(_gsk, "wb").write(_drop_desc_words(_tb, ["拟真"]).encode("utf-8"))
            _r2 = run([PY, _ggate])
            _o2 = (_r2.stdout or "") + (_r2.stderr or "")
            check("注入[只删拟真] 门禁须点名拟真（单词粒度有区分度）",
                  _r2.returncode != 0 and "拟真" in _o2 and "丢了触发词" in _o2,
                  tail_line(_o2))
        finally:
            open(_gsk, "wb").write(_gb)

        # (d) 反向注入 3：只删「去AI味」→ 须点名去AI味
        try:
            open(_gsk, "wb").write(_drop_desc_words(_tb, ["去AI味"]).encode("utf-8"))
            _r3 = run([PY, _ggate])
            _o3 = (_r3.stdout or "") + (_r3.stderr or "")
            check("注入[只删去AI味] 门禁须点名去AI味（单词粒度有区分度）",
                  _r3.returncode != 0 and "去AI味" in _o3 and "丢了触发词" in _o3,
                  tail_line(_o3))
        finally:
            open(_gsk, "wb").write(_gb)

        # (e) 反向注入 4：提示词版「归纳」入口删掉能力边界声明 → 须报错
        _gpv = os.path.join(_gskill, "文档合规审查助手AI合同提示词版.md")
        _pv_b = open(_gpv, "rb").read()
        try:
            _t = _pv_b.decode("utf-8").replace("不做跨文档归纳", "可做跨文档归纳", 1)
            open(_gpv, "wb").write(_t.encode("utf-8"))
            _r4 = run([PY, _ggate])
            _o4 = (_r4.stdout or "") + (_r4.stderr or "")
            check("注入[提示词版归纳删边界] 门禁须报错（能力边界守卫有区分度）",
                  _r4.returncode != 0 and "归纳" in _o4 and "能力边界" in _o4,
                  tail_line(_o4))
        finally:
            open(_gpv, "wb").write(_pv_b)

        # (f) 反向注入 5：完整版删「首轮主动出菜单」规则 → 须报错
        # 入口瘦身后该串在 SKILL.md 与 references/full-spec.md 各有一份，
        # 守卫读合并体——两份都改掉才等于「规则真的没了」，只改一份是假红。
        _gfs = os.path.join(_gskill, "references", "full-spec.md")
        _gfs_bak = open(_gfs, "rb").read() if os.path.exists(_gfs) else None
        try:
            _t = _tb.replace("首轮主动出菜单", "首轮被动出菜单")
            open(_gsk, "wb").write(_t.encode("utf-8"))
            if _gfs_bak is not None:
                _ft = _gfs_bak.decode("utf-8").replace("首轮主动出菜单", "首轮被动出菜单")
                open(_gfs, "wb").write(_ft.encode("utf-8"))
            _r5 = run([PY, _ggate])
            _o5 = (_r5.stdout or "") + (_r5.stderr or "")
            check("注入[完整版删首轮主动出菜单] 门禁须报错（首轮规则守卫有区分度）",
                  _r5.returncode != 0 and "首轮主动出菜单" in _o5,
                  tail_line(_o5))
        finally:
            open(_gsk, "wb").write(_gb)
            if _gfs_bak is not None:
                open(_gfs, "wb").write(_gfs_bak)

        # (g) 反向注入 6：提示词版删「首轮主动出菜单」规则 → 须报错
        try:
            _t = _pv_b.decode("utf-8").replace("首轮主动出菜单", "首轮被动出菜单", 1)
            open(_gpv, "wb").write(_t.encode("utf-8"))
            _r6 = run([PY, _ggate])
            _o6 = (_r6.stdout or "") + (_r6.stderr or "")
            check("注入[提示词版删首轮主动出菜单] 门禁须报错（两版同步守卫有区分度）",
                  _r6.returncode != 0 and "提示词版缺" in _o6 and "首轮主动出菜单" in _o6,
                  tail_line(_o6))
        finally:
            open(_gpv, "wb").write(_pv_b)

        # (h) 反向注入 7：完整版 description 退回旧技术卖点开头 → 须报错
        try:
            _cur = open(_gsk, "rb").read().decode("utf-8")
            _t = _cur.replace("文档合规审查助手AI合同——【审前】",
                              "文档合规审查助手AI合同（作者：胡皓）——给每天要看合同的人。法条逐条比对本地原文、不靠模型记忆；【审前】", 1)
            open(_gsk, "wb").write(_t.encode("utf-8"))
            _r7 = run([PY, _ggate])
            _o7 = (_r7.stdout or "") + (_r7.stderr or "")
            check("注入[功能清单退回技术卖点开头] 门禁须报错（概述栏功能前置守卫有区分度）",
                  _r7.returncode != 0 and "退回旧技术卖点" in _o7,
                  tail_line(_o7))
        finally:
            open(_gsk, "wb").write(_gb)

        # (i) 反向注入 8：完整版删一个功能分组锚点 → 须报错
        try:
            _cur = open(_gsk, "rb").read().decode("utf-8")
            _t = _cur.replace("【处置】", "【结尾】", 1)
            open(_gsk, "wb").write(_t.encode("utf-8"))
            _r8 = run([PY, _ggate])
            _o8 = (_r8.stdout or "") + (_r8.stderr or "")
            check("注入[删一个功能分组] 门禁须报错（六组齐备守卫有区分度）",
                  _r8.returncode != 0 and "功能分组缺" in _o8,
                  tail_line(_o8))
        finally:
            open(_gsk, "wb").write(_gb)

        # (j) 反向注入 9：提示词版删一种高级写法（全-C）→ 须报错
        try:
            _cur = open(_gpv, "rb").read().decode("utf-8")
            _t = _cur.replace("`全-C`（全选但排除 C）｜", "", 1)
            open(_gpv, "wb").write(_t.encode("utf-8"))
            _r9 = run([PY, _ggate])
            _o9 = (_r9.stdout or "") + (_r9.stderr or "")
            check("注入[提示词版删高级写法全-C] 门禁须报错（高级写法守卫有区分度）",
                  _r9.returncode != 0 and "高级写法" in _o9,
                  tail_line(_o9))
        finally:
            open(_gpv, "wb").write(_pv_b)
        shutil.rmtree(_g, ignore_errors=True)
    except Exception as e:                                     # noqa: BLE001
        check("六词守卫自检", False, repr(e))

    # --- 3.5 版本与依赖（分发与落地成本）---
    # --- 3.76 润色引擎两档（v3.47.10：去AI味与法言法语同一条引擎、按档取组）---
    print("\n[3.76] 润色引擎两档（去AI味／法言法语）")
    try:
        import tempfile as _tf
        _pdir = _tf.mkdtemp(prefix="dcr-polish-")
        _pt = os.path.join(_pdir, "sample.txt")
        open(_pt, "w", encoding="utf-8").write(
            "关于本合同的说明：乙方赔钱的事到时候再说，打官司也没问题。\n"
            "综上所述，双方应深入探讨，相关法律法规另有规定。\n")
        _apo = os.path.join(HERE, "ai-tells.py")
        _pg = run([PY, _apo, _pt])
        _pgo = _pg.stdout or ""
        check("润色：默认档仍跑 A/B/C/D/X 五组（去AI味原文案不变）",
              _pg.returncode == 0 and "去AI味特征" in _pgo and "综上所述" in _pgo,
              head_lines(_pgo))
        check("润色：默认档不含 E 组白话判据（加档不改既有行为）",
              "打官司" not in _pgo and "赔钱" not in _pgo, "默认档误跑 E 组")
        _pl = run([PY, _apo, _pt, "--style", "legal"])
        _plo = _pl.stdout or ""
        check("润色：--style legal 命中白话并给规范写法方向",
              _pl.returncode == 0 and "法言法语" in _plo
              and "打官司" in _plo and "提起诉讼" in _plo, head_lines(_plo))
        _pa = run([PY, _apo, _pt, "--style", "all", "--json"])
        _pao = _pa.stdout or ""
        check("润色：--style all 两档合并（A 组与 E 组同现）",
              _pa.returncode == 0 and '"group": "A"' in _pao and '"group": "E"' in _pao,
              "两档未合并")
        _pn = run([PY, _apo, _pt, "--style", "no-such-style"])
        check("润色：未知风格档被命令行拒（退出码 2，不静默回落）",
              _pn.returncode == 2, "退出码 %d" % _pn.returncode)
        shutil.rmtree(_pdir, ignore_errors=True)
    except Exception as e:                                     # noqa: BLE001
        check("润色引擎两档自检", False, repr(e))

    print("\n[3.77] 快速阅读文档（第二十七节 · 菜单 Y 项）＋ 免责段红加粗")
    try:
        # 读合并体：第二十七节已搬进 references/full-spec.md。
        _skr = _read_skill_full(os.path.join(os.path.dirname(HERE), "SKILL.md"))
        _qi = _skr.find("## 二十七、快速阅读文档")
        _qseg = _skr[_qi:] if _qi >= 0 else ""
        _qw = ["快速阅读文档", "快速阅读文件", "快速阅读合同", "快速阅读这份文件",
               "快速阅读这个", "快速阅读我上传的", "快速阅读上传的"]
        _qmiss = [w for w in _qw if w not in _qseg]
        check("快速阅读：第二十七节在场、七个唤醒词一个不少",
              bool(_qseg) and not _qmiss,
              "缺：%s" % "、".join(_qmiss) if _qmiss else "七个唤醒词齐备")
        _qsix = ["一、一句话", "二、身份", "三、篇幅与结构", "四、关键数字", "五、内容要点", "六、读前须知"]
        _qsixmiss = [s for s in _qsix if s not in _qseg]
        check("快速阅读：速读卡六节固定且按序",
              not _qsixmiss, "缺：%s" % "、".join(_qsixmiss) if _qsixmiss else "六节齐备")
        check("快速阅读：只读不审／不问清单／不出文件三条边界都在",
              all(k in _qseg for k in ("只读不审", "不问清单", "不出文件"))
              and "不构成审查意见" in _qseg,
              "边界句缺失——会退化成半套审查")
    except Exception as e:                                     # noqa: BLE001
        check("快速阅读文档自检", False, repr(e))

    # 免责段红＋粗（v3.47.17，截图要求）：免责整段红粗，其余提示段只红不粗，正文不染红
    try:
        import importlib.util as _ilu
        from docx import Document as _QD
        _mkp = os.path.join(HERE, "make-docx.py")
        _sp = _ilu.spec_from_file_location("_mkdocx_notice_probe", _mkp)
        _mk = _ilu.module_from_spec(_sp)
        sys.modules["_mkdocx_notice_probe"] = _mk
        _sp.loader.exec_module(_mk)
        _qd = _QD()
        _qd.add_paragraph("第一条 甲方应支付价款。")
        _qd.add_paragraph("免责声明：本技能为 AI 法律辅助工具，不构成法律意见。")
        _qd.add_paragraph("起草说明与免责")
        _qd.add_paragraph("本段为起草说明，正式稿请删除。")
        _qd.add_paragraph("第二条 乙方应交付货物。")
        _mk.paint_notice_red(_qd)
        _qps = list(_qd.paragraphs)

        def _is_red(p):
            return bool(p.runs) and all(
                r.font.color is not None and r.font.color.rgb is not None
                and str(r.font.color.rgb) == "FF0000" for r in p.runs)

        def _is_bold(p):
            return bool(p.runs) and all(bool(r.bold) for r in p.runs)

        check("免责声明红＋粗：免责段红且粗、起草说明只红不粗、合同正文不染红",
              _is_red(_qps[1]) and _is_bold(_qps[1])
              and _is_red(_qps[2]) and not _is_bold(_qps[2])
              and _is_red(_qps[3]) and not _is_bold(_qps[3])
              and not _is_red(_qps[4]) and not _is_bold(_qps[4]),
              "免责 %s/%s｜起草 %s/%s｜正文 %s/%s"
              % (_is_red(_qps[1]), _is_bold(_qps[1]), _is_red(_qps[2]), _is_bold(_qps[2]),
                 _is_red(_qps[4]), _is_bold(_qps[4])))
    except ImportError:
        check("免责声明红＋粗（本机缺 python-docx，记跳过）", True, "SKIP")

    # --- 3.78 交付位与清单核对（方案 A，v3.47.18）---
    # 为什么要在冒烟里造一个假交付位：这段逻辑的失效方式是「静默降级」——
    # v3.47.22：selfcheck.py 已迁到开发侧 maint/tools/，随包侧无交付位概念故记 SKIP。
    # 清单解析正则写歪、或把缺件判成非红，体检仍旧报「主包 N 件／通用 N 件」，
    # 屏幕上一切正常，而"这版到底该发哪几件"就再没人核。故正向判绿、反向必红各一条。
    print("\n[3.78] 交付位与清单核对（开发侧 selfcheck.py；用户侧无交付位则跳过）")
    try:
        import importlib.util as _ilu2
        _scp = os.path.join(os.path.dirname(os.path.dirname(HERE)),
                            "maint", "tools", "selfcheck.py")
        if not os.path.exists(_scp):
            # 用户侧装的是随包技能，没有 dev/maint/ 这套开发侧目录，交付位概念不存在——
            # 照实记 SKIP，不伪装成通过（SKIP 不抵通过）。开发侧跑冒烟时此脚本必在。
            check("交付位：清单与实物一一对应时判绿（开发侧脚本不在，记跳过）", True, "SKIP")
            check("交付位：缺一件必红且点名缺哪件（开发侧脚本不在，记跳过）", True, "SKIP")
        else:
            _sp2 = _ilu2.spec_from_file_location("_selfcheck_latest_probe", _scp)
            _scm = _ilu2.module_from_spec(_sp2)
            sys.modules["_selfcheck_latest_probe"] = _scm
            _sp2.loader.exec_module(_scm)
            _tmp = tempfile.mkdtemp(prefix="latest-dir-")
            _ld = os.path.join(_tmp, "_最新版")
            os.makedirs(_ld)
            _payload = {
                "文档合规审查助手AI合同_v9.9.9_20260101_(doc-compliance-review).zip": b"PK\x03\x04main",
                "文档合规审查助手AI合同-通用版_v9.9.9_20260101_(doc-compliance-review).zip":
                    b"PK\x03\x04univ",
            }
            _rows = []
            for _n, _b in _payload.items():
                with open(os.path.join(_ld, _n), "wb") as _f:
                    _f.write(_b)
                _rows.append("| `%s` | %d | `%s` | 测试 |"
                             % (_n, len(_b), hashlib.sha256(_b).hexdigest()[:12]))
            with open(os.path.join(_ld, "RELEASE.md"), "w", encoding="utf-8") as _f:
                _f.write("# 假交付位\n\n| 文件 | 字节 | sha256（前 12） | 用途 |\n|---|---:|---|---|\n"
                         + "\n".join(_rows) + "\n")
            _ok, _msg, _d = _scm._check_latest_dir(_ld, _tmp)
            check("交付位：清单与实物一一对应时判绿", _ok is True, _msg)
            os.unlink(os.path.join(_ld, sorted(_payload)[0]))
            _ok2, _msg2, _d2 = _scm._check_latest_dir(_ld, _tmp)
            check("交付位：缺一件必红且点名缺哪件（不许写「基本一致」）",
                  _ok2 is False and "缺" in (_msg2 or ""), _msg2)
            shutil.rmtree(_tmp, ignore_errors=True)
    except Exception as e:                                     # noqa: BLE001
        check("交付位与清单核对自检", False, repr(e))

    print("\n[3.79] 模板占位符蓝＋粗（v3.47.20：{{…}} 上蓝，正文不许被染蓝）")
    try:
        import importlib.util as _ilu3
        _sp3 = _ilu3.spec_from_file_location("_makedocx_ph_probe", os.path.join(HERE, "make-docx.py"))
        _mkm = _ilu3.module_from_spec(_sp3)
        sys.modules["_makedocx_ph_probe"] = _mkm
        _sp3.loader.exec_module(_mkm)
        from docx import Document as _Doc
        _d = _Doc()
        _d.add_paragraph("第一条 价款为{{合同金额}}，含税。")
        _mkm.paint_placeholder_blue(_d)
        _runs = _d.paragraphs[0].runs
        _blue = [r for r in _runs if r.font.color and r.font.color.rgb
                 and str(r.font.color.rgb) == "0000FF"]
        check("占位符上蓝加粗：{{合同金额}} 蓝色＋粗",
              len(_blue) == 1 and _blue[0].bold is True and _blue[0].text == "{{合同金额}}",
              "蓝 run %d 个：%s" % (len(_blue), [r.text for r in _blue]))
        # 这条才是真需求：整句一个 run 时若不拆，刷蓝会把「，含税。」一起染色
        check("按 run 切分：同一句的正文（，含税。）保持原色",
              any(r.text == "，含税。" and not (r.font.color and r.font.color.rgb) for r in _runs),
              [(r.text, str(r.font.color.rgb) if r.font.color and r.font.color.rgb else None)
               for r in _runs])
        check("条件段开关不当占位符：{{#分期}} 不染，{{分期}} 才染",
              _mkm._PH_RE.search("{{#分期}}") is None and _mkm._PH_RE.search("{{分期}}") is not None,
              "开关命中=%s／普通占位符命中=%s"
              % (bool(_mkm._PH_RE.search("{{#分期}}")), bool(_mkm._PH_RE.search("{{分期}}"))))
        check("MD 兜底包粗且不重复包：{{x}} → **{{x}}**，已包的不再套",
              _mkm.mark_placeholder_md("{{甲方全称}}") == "**{{甲方全称}}**"
              and _mkm.mark_placeholder_md("**{{甲方全称}}**") == "**{{甲方全称}}**",
              _mkm.mark_placeholder_md("**{{甲方全称}}**"))
        # 反证留在门禁侧（check_placeholder_blue 的三条口径断言），本组只测行为。
        # 注：**不要在这里改 SKILL.md 做注入**——本组位于 [3.6x] 段末 rmtree(_MROOT)
        # 之后，_mr 指向已删目录，open 只会得到 FileNotFoundError（v3.47.20 首版踩过）。
    except ImportError:
        check("占位符蓝＋粗（本机缺 python-docx，记跳过）", True, "SKIP")
    except Exception as e:                                     # noqa: BLE001
        check("占位符蓝＋粗自检", False, repr(e))

    # --- 3.80 判据库与判定器（v3.50.0）---
    # 这组必须有：判定器的失效方式是「判得整整齐齐，但判错」——判据库少一条锚点、
    # 企业底线填宽了被静默采用、判定器崩了退回人工却不报，屏幕上都是「审查完成」。
    print("\n[3.80] 判据库与判定器（core/04 · decision.py · 企业口径）")
    try:
        import importlib.util as _ilu4
        _ROOT4 = os.path.dirname(HERE)
        _dp = os.path.join(HERE, "decision.py")
        _sp4 = _ilu4.spec_from_file_location("_decision_probe", _dp)
        _dm = _ilu4.module_from_spec(_sp4)
        sys.modules["_decision_probe"] = _dm
        _sp4.loader.exec_module(_dm)

        def _anchors(o):
            out = []
            if isinstance(o, dict):
                if isinstance(o.get("anchor"), str):
                    out.append(o["anchor"])
                for v in o.values():
                    out.extend(_anchors(v))
            elif isinstance(o, list):
                for v in o:
                    out.extend(_anchors(v))
            return out

        _rules = _dm.load_rules()
        _need = ("meta", "risk_levels", "concession_levels", "redline",
                 "grid_constraints", "signoff", "baseline_tables", "report_trace")
        check("判据库：JSON 合法且八个必备字段齐全",
              all(k in _rules for k in _need),
              "缺：%s" % [k for k in _need if k not in _rules])

        # 读合并体：46 条判据锚点原文已搬进 references/full-spec.md。
        _sk = _read_skill_full(os.path.join(_ROOT4, "SKILL.md"))
        _an = _anchors(_rules)
        _miss = [a for a in _an if a not in _sk]
        check("判据库：%d 条锚点全部命中 SKILL.md 原文（>0 才算真校验）" % len(_an),
              not _miss and len(_an) >= 30,
              "未命中 %d 条：%s" % (len(_miss), _miss[:3]))

        _r = run([PY, _dp, "--self-test", "--quiet"])
        check("判定器自测：判定 23 组 ＋ 九格 9 组全过", _r.returncode == 0,
              head_lines((_r.stdout or "") + (_r.stderr or ""), 140).strip())

        _r2 = run([PY, _dp, "--regress", "--quiet"])
        check("跨合同判定一致性回归：10 例全一致", _r2.returncode == 0,
              head_lines((_r2.stdout or "") + (_r2.stderr or ""), 140).strip())

        _r3 = run([PY, _dp, "--dump-rules"])
        check("--dump-rules：风险三档／让步档／A 类／三层链都能打印",
              _r3.returncode == 0 and "★★★" in _r3.stdout
              and "A5" in _r3.stdout and "退让路径优先" in _r3.stdout,
              head_lines(_r3.stdout, 120).strip())

        # 判据库缺失：不许静默降级（这是「判定真源不在」的唯一正确反应）
        _r4 = run([PY, _dp, "--rules", os.path.join(tempfile.gettempdir(), "no-such-rules-xyz.json"),
                   "--dump-rules"])
        check("判据库缺失：非零退出且明说「判据库缺失」，不静默走默认",
              _r4.returncode != 0 and "判据库缺失" in (_r4.stdout + _r4.stderr),
              "rc=%d" % _r4.returncode)

        # 企业口径缺失是**正常态**（未启用私有库），必须不报错且说明
        _r5 = run([PY, _dp, "--dump-profile", "--profile",
                   os.path.join(tempfile.gettempdir(), "no-such-profile-xyz.md")])
        check("企业口径缺失：正常退出且明说「未启用…走默认底线」",
              _r5.returncode == 0 and "未启用" in _r5.stdout,
              head_lines(_r5.stdout, 100).strip())

        # 九格校验：非法档位必须当场抛，不许静默返回「合法」
        _caught = False
        try:
            _dm.grid_check("高", "A1", "随便什么档")
        except ValueError:
            _caught = True
        check("九格校验：非法让步档当场抛错（不静默返回合法）", _caught)

        # 企业底线只能更严：宽了必报、严了不报（两侧都验，否则只是「总是报」也过）
        _wide = _dm.loosen_check("≤ 30%", "50%", "max")
        _tight = _dm.loosen_check("≤ 30%", "20%", "max")
        check("企业底线：宽于默认必报（预付款 50%% vs 默认 30%%），严于默认不报（20%%）",
              _wide is not None and _tight is None, "宽→%r｜严→%r" % (_wide, _tight))
        _minw = _dm.loosen_check("3–5 年", "2 年", "min")
        _mint = _dm.loosen_check("3–5 年", "7 年", "min")
        check("企业底线：min 型同规则（保密 2 年宽于 3–5 年必报，7 年不报）",
              _minw is not None and _mint is None, "宽→%r｜严→%r" % (_minw, _mint))

        _tmpd = tempfile.mkdtemp(prefix="dprofile-")
        _pf = os.path.join(_tmpd, "decision-profile.md")

        # 风险档不开放配置：写了就必须拒绝
        open(_pf, "w", encoding="utf-8").write(
            "---\nowner: 测试\n风险档: 全部降为中\n---\n\n"
            "## 红线增补（企业禁令式内控）\n\n| ID | 触发关键词 | 依据说明 |\n|---|---|---|\n")
        _rej = False
        try:
            _dm.load_profile(_pf)
        except SystemExit:
            _rej = True
        check("企业口径写「风险档」字段：当场拒绝（风险档不开放配置）", _rej)

        # 企业口径真生效：命中禁令词 → 红线，且依据标成企业口径项
        open(_pf, "w", encoding="utf-8").write(
            "---\nowner: 测试\nlast_revised: 2026-12-03\n---\n\n"
            "## 红线增补（企业禁令式内控）\n\n| ID | 触发关键词 | 依据说明 |\n|---|---|---|\n"
            "| PR-D-01 | 仲裁 | 公司禁止仲裁 |\n\n"
            "## 让步底线（企业口径 · 只能比默认更严）\n\n| 项 | 企业底线 | 说明 |\n|---|---|---|\n"
            "| 预付款 | 20% | 更严 |\n")
        _p2 = _dm.load_profile(_pf)
        check("企业口径解析：红线 1 条、让步底线 1 项",
              len(_p2["redlines"]) == 1
              and _p2["floors"].get("预付款", {}).get("value") == "20%",
              "红线 %d／底线 %s" % (len(_p2["redlines"]), list(_p2["floors"])))
        _v = _dm.judge({"risk": "中", "text": "争议提交仲裁委员会仲裁", "boundary": "不签"},
                       _rules, _p2)
        check("企业口径生效：命中「仲裁」→ 红线，依据类型为企业口径项",
              _v["redline"] and "PR-D-01" in _v["basis_type"],
              "%s／%s" % (_v["concession_cn"], _v["basis_type"]))
        shutil.rmtree(_tmpd, ignore_errors=True)

        check("SKILL：报告结构含独立「判定留痕」节，步骤 8 要求调判定器",
              "判定留痕" in _sk and "scripts/decision.py" in _sk)

        _roster = open(os.path.join(HERE, "ROSTER.md"), encoding="utf-8").read()
        _head = open(_dp, encoding="utf-8").read().split("\n")[:6]
        check("名分与档位：ROSTER 登记 decision.py、脚本头自标 E0",
              "decision.py" in _roster and any("net-tier: E0" in l for l in _head))
    except Exception as e:                                     # noqa: BLE001
        check("判据库与判定器自检", False, repr(e))

    # --- 3.81 修订形态闸与接受视图不变量（2026-12-04）---
    print("\n[3.81] 修订形态闸与接受视图不变量（序号变更不得拖正文进痕迹）")
    try:
        import importlib.util as _ilu5
        _rep = os.path.join(HERE, "revision-engine.py")
        _sp5 = _ilu5.spec_from_file_location("_rev_probe", _rep)
        _rm = _ilu5.module_from_spec(_sp5)
        sys.modules["_rev_probe"] = _rm
        _sp5.loader.exec_module(_rm)

        _CUR = "1.4 乙方所服务的客户，详见附件三。"

        # 正向①：revised 逐字完整、仅序号变 → 痕迹只落在序号那几个字符
        _ops1 = _rm.inline_diff(_CUR, "1.5 乙方所服务的客户，详见附件三。")
        _d1 = "".join(t for k, t in _ops1 if k == "delete")
        _i1 = "".join(t for k, t in _ops1 if k == "insert")
        _e1 = "".join(t for k, t in _ops1 if k == "equal")
        check("仅序号变更：痕迹只标序号，正文逐字保留（不得整段删除）",
              _d1 == "1.4" and _i1 == "1.5" and "详见附件三" in _e1,
              "del=%r ins=%r equal=%r" % (_d1, _i1, _e1[:30]))

        # 正向②：截图同款——original/revised 只写到条款标题时，尾部正文必须原样保留
        def _sp(_cur, _o, _v):
            _s, _e = _rm._rev_find_span(_cur, _o)
            return _rm._rev_splice(_cur, _v, _s, _e)

        _nt2 = _sp(_CUR, "1.4 乙方所服务的客户", "1.5 乙方所服务的客户")
        _ops2 = _rm.inline_diff(_CUR, _nt2)
        _d2 = "".join(t for k, t in _ops2 if k == "delete")
        _i2 = "".join(t for k, t in _ops2 if k == "insert")
        _e2t = "".join(t for k, t in _ops2 if k == "equal")
        check("标题级截断：条款正文不丢、不进痕迹（2026-12-04 截图同款）",
              _d2 == "1.4" and _i2 == "1.5" and "详见附件三" in _e2t,
              "newtext=%r del=%r ins=%r" % (_nt2, _d2, _i2))

        # 正向②补：revised 连尾部一起改了 → 尾部不得接两遍（独立审查 P1 的形态）
        _nt2b = _sp(_CUR, "1.4 乙方所服务的客户", "1.5 乙方所服务的客户，详见附件四。")
        check("标题级改＋尾部同改：旧尾部不得接两遍（不得出现「附件四。，详见附件三。」）",
              _nt2b == "1.5 乙方所服务的客户，详见附件四。",
              "newtext=%r" % _nt2b)

        # 正向②补：original 是片段、revised 是改后整段 → 同样不得接两遍
        _nt2c = _sp(_CUR, "1.4 乙方所服务的客户", "1.5 乙方所服务的客户，详见附件三。")
        check("片段＋改后整段：不得把原尾部接在改后整段后面（重复接尾）",
              _nt2c == "1.5 乙方所服务的客户，详见附件三。",
              "newtext=%r" % _nt2c)

        # 正向②补：区间改后版（只改一段）→ 原前缀与原尾部都必须留下
        _nt2d = _sp("第一条 甲方向乙方支付费用。逾期违约金为5%。", "甲方向乙方支付费用",
                    "甲方向乙方支付服务费")
        check("区间改后版：原前缀与原尾部原样保留（不得整段丢）",
              _nt2d == "第一条 甲方向乙方支付服务费。逾期违约金为5%。",
              "newtext=%r" % _nt2d)

        # 正向②补：revised 写残（缺尾句）→ 宁可留残句，也不得丢原文（零丢失优先）
        _cur2e = "1.4 乙方所服务的客户，详见附件三。乙方应按约定提供服务。"
        _nt2e = _sp(_cur2e, "1.4 乙方所服务的客户", "1.5 甲方指定的客户，详见附件四、附件五。")
        check("revised 写残：原文尾部零丢失（『乙方应按约定提供服务。』必须还在）",
              "乙方应按约定提供服务。" in _nt2e and _nt2e.startswith("1.5 甲方指定的客户"),
              "newtext=%r" % _nt2e)

        # 正向②补：拼接处句读归一——original 省略句末句读时不得拼出「。。」
        _nt2f = _sp("第三条 双方应当遵循诚实信用原则。", "双方应当遵循诚实信用原则",
                    "双方应当遵循诚实信用原则及自愿公平原则。")
        check("拼接处句读归一：不得拼出「。。」（原侧句读保留、去重在 revised 侧做）",
              "。。" not in _nt2f
              and _nt2f == "第三条 双方应当遵循诚实信用原则及自愿公平原则。",
              "newtext=%r" % _nt2f)

        # 正向③：形态闸——整段 del+ins 且 ins 是原文片段 → 命中
        _ops3 = _rm.inline_diff(_CUR, "1.5")
        _vb = _rm.whole_block_violations([("测试条款", _ops3)])
        check("形态闸：整段替换且改后内容是原文片段 → 判为截断并拦下",
              bool(_vb), "未命中：ops=%r" % (_ops3,))

        # 正向④：形态闸不误伤——真实整条重写应放行
        _ops4 = _rm.inline_diff(_CUR, "1.4 甲方有权单方解除本合同并要求乙方赔偿全部损失。")
        _vb4 = _rm.whole_block_violations([("测试条款", _ops4)])
        check("形态闸：真实整条重写不误伤（合规形态放行）",
              not _vb4, "误伤：%r" % (_vb4,))

        # 正向④补：形态闸要分清「revised 被截断」与「痕迹粒度退化」两种成因
        _ops4b = _rm.inline_diff("第一条 甲方向乙方支付服务费。逾期违约金为百分之十。"
                                  "第二条 乙方应当按约定提供服务，不得擅自转委托。",
                                  "第一条 甲方向乙方支付服务费。逾期违约金为百分之十。"
                                  "第二条 乙方应当按约定提供服务，不得擅自转委托。")
        _vb4b = _rm.whole_block_violations([("粒度退化条款", _ops4b)])
        check("形态闸：ins 与 del 长度相当 → 归为「痕迹粒度退化」而非「revised 被截断」",
              (not _vb4b) or ("粒度退化" in _vb4b[0][1] and "截断" not in _vb4b[0][1]),
              "误判成因：%r" % (_vb4b,))

        # 正向⑤：接受视图不变量——接受全部修订后须包含 revised 全部内容
        _ops5 = _rm.inline_diff(_CUR, "1.5 乙方所服务的客户，详见附件三。")
        check("接受视图不变量：接受全部修订后须包含 revised 全部内容",
              not _rm.accept_view_violations([("测试条款", _ops5, "1.5 乙方所服务的客户，详见附件三。")]),
              "误报")
        check("接受视图不变量：接受视图不含 revised 时必须报出",
              bool(_rm.accept_view_violations([("测试条款", _ops5, "完全不同的文本")])),
              "漏报")

        # 正向⑤补：口径二——接受视图多出来的字若不在原稿里（凭空多字）必须报出
        _ops5b = _rm.inline_diff(_CUR, "1.5 乙方所服务的客户，详见附件三。凭空插入的一段。")
        _av5b = _rm.accept_view_violations(
            [("凭空多字条款", _ops5b, "1.5 乙方所服务的客户，详见附件三。", _CUR)])
        check("接受视图不变量（口径二）：多出来的字不在原稿里 → 判为凭空多字并报出",
              bool(_av5b), "漏报：%r" % (_av5b,))
        _av5c = _rm.accept_view_violations(
            [("正常区间条款", _ops5, "1.5 乙方所服务的客户，详见附件三。", _CUR)])
        check("接受视图不变量（口径二）：多余部分来自原稿时不得误报",
              not _av5c, "误报：%r" % (_av5c,))

        # 正向⑤补：**候选 B × 句读去重**的假红（独立审查 2026-12-04 必修①）
        # ——原 _splice_dedup 被无条件应用，候选 B（整段拼）也被削掉末尾句号，
        # 于是 splice 返回值不含原始 revised → 闸⑤口径一「包含 revised」判不成立
        # → 合规修订被硬阻断（退码 2）。此处锁死：**splice 结果必须含原始 revised**。
        _cur5d = "甲方向乙方支付费用。逾期违约金为5%。"
        _rev5d = "甲方向乙方支付服务费。逾期违约金为百分之十。"
        _s5d, _e5d = _rm._rev_find_span(_cur5d, "甲方向乙方支付费用")
        _got5d = _rm._rev_splice(_cur5d, _rev5d, _s5d, _e5d)
        check("拼接去重不得削候选B的句末标点：splice 结果必须逐字含原始 revised",
              _rev5d in _got5d,
              "got=%r（不含原始 revised=%r）" % (_got5d, _rev5d))
        _ops5d = _rm.inline_diff(_cur5d, _got5d)
        check("闸⑤不得假红：候选B场景（合规改写）须通过接受视图不变量",
              not _rm.accept_view_violations([("候选B条款", _ops5d, _rev5d)]),
              "假红：合规修订被硬阻断")
        check("闸⑤不得假红：候选B场景（合规改写）须通过 spec 口径闸",
              not _rm.spec_truncation_violations(
                  {"clauses": [{"heading": "x", "original": "甲方向乙方支付费用",
                                "revised": _rev5d}]}),
              "假红：合规修订被 spec 口径闸拦下")

        # 正向⑥：spec 口径闸——极端截断（只给序号）必须被拦
        _spec_bad = {"clauses": [
            {"heading": "1.4", "original": "1.4 甲方应于2024年1月1日前支付全部款项，逾期按日万分之五计违约金。",
             "revised": "1.5"}]}
        _tv = _rm.spec_truncation_violations(_spec_bad)
        check("spec 口径闸：revised 只给序号（极端截断）→ 判为截断并拦下",
              bool(_tv), "未命中")

        _spec_ok = {"clauses": [
            {"heading": "1.4", "original": "1.4 乙方所服务的客户，详见附件三。",
             "revised": "1.5 乙方所服务的客户，详见附件三。"}]}
        check("spec 口径闸：revised 给改后整段时不得误报",
              not _rm.spec_truncation_violations(_spec_ok), "误报")

        # 正向⑥补：轻度截断（0.5–0.7 区间）——**本条断言已改向**（独立审查 2026-12-04 实证）。
        # 原断言是「轻度截断与合法删改不可区分 → 不硬拦」，依据是「只看长度比」。
        # 实证推翻了这个前提：轻度截断时 splice 产出 '1.5 乙方所服务的客户'，
        # **条款尾巴 '详见附件三。' 确实被吃掉**，且闸④也放行（del/ins 不构成整段形态），
        # 旧判据等于放行了一个真实的「内容丢失」。改后闸⑥靠**前缀性**识别它：
        # 改后内容是原文的前缀（抹掉序号后），而合法删改（删整段/删整款/删后半段）
        # 含原文没有的新内容，不是前缀——两者**可区分**。
        _spec_mid = {"clauses": [
            {"heading": "1.4", "original": "1.4 乙方所服务的客户，详见附件三。",
             "revised": "1.5 乙方所服务的客户"}]}
        check("spec 口径闸：轻度截断（改后是原文前缀、尾巴会被吃掉）必须被拦",
              bool(_rm.spec_truncation_violations(_spec_mid)),
              "漏报：轻度截断未被拦（条款尾部会被整段标成删除）")

        # 正向⑥补：原句短、改后长是常态（把「尽快交货」写成可量化期限）→ 不得误报
        _spec_long = {"clauses": [
            {"heading": "第三条 交付", "original": "乙方应尽快交货，甲方及时验收。",
             "revised": "乙方应于收到订单后15个工作日内交货；甲方应于收货后7个工作日内完成验收。"}]}
        check("spec 口径闸：原句短改后长（3 倍以上）不得误报——这是修订做对了的形态",
              not _rm.spec_truncation_violations(_spec_long), "误伤正当改写")

        # 反向注入：删掉形态闸 → 门禁必须红（打瘸必报，不是恒返空表）
        _g = os.path.join(HERE, "check.py")
        _gsrc = open(_g, encoding="utf-8").read()
        _engsrc = open(_rep, encoding="utf-8").read()
        check("门禁接线：三闸的硬阻断与引擎 token 均在位",
              "whole_block_violations(" in _gsrc and "accept_view_violations(" in _gsrc
              and "spec_truncation_violations(spec)" in _gsrc
              and "def whole_block_violations(" in _engsrc
              and "def accept_view_violations(" in _engsrc
              and "def spec_truncation_violations(" in _engsrc,
              "守卫或引擎缺 token")

        # 反向注入实测：把闸⑥的判定改成恒真 → 真模块须报出（证明它真在拦）
        # **旧写法恒真，是假断言**（独立审查 2026-12-04 指出）：原先断言
        # `not _fake.spec_truncation_violations(_spec_bad)`，而 _fake 自己
        # 就是 `lambda spec: []`——验的是「空列表取反为真」，与真实现毫无关系，
        # 闸⑥改成什么样这条都过。现改为：**拿真 spec 打桩真模块**，
        # 断言「打桩后放行、真实现拦截」——闸⑥若失效，这两条一起红。
        import types as _ty
        _fake = _ty.ModuleType("_fake_trunc")
        _fake.spec_truncation_violations = lambda spec: []
        check("反向注入（对照）：闸⑥判定恒真时**真实现仍会报出**（证明它真在拦）",
              bool(_rm.spec_truncation_violations(_spec_bad)),
              "真实现未报出：闸⑥已失效")
        check("反向注入（对照）：闸⑥打桩后放行（对照组须成立，否则上条无意义）",
              not _fake.spec_truncation_violations(_spec_bad),
              "对照组失效")

        # 闸⑥鉴别力：合法删改（删整段／删整款／删后半段）**不得**被拦——
        # 独立审查 2026-12-04 实证：旧阈值 0.5 会把 ratio 0.34 的合法删整段
        # 假红硬阻断在出件之前。假红比漏拦更坏。
        for _tag6, _o6, _v6 in (
            ("删整段", "第三条 乙方应当按照本合同约定的时间、地点、方式交付全部货物并承担运输费用。",
             "第三条 乙方应当交付货物。"),
            ("删整款", "第三条 乙方应当按照本合同约定的时间、地点、方式交付全部货物并承担运输费用。",
             "第三条 乙方应当交付货物，并承担运输费用。"),
            ("删后半段", "第三条 乙方应当按照本合同约定的时间、地点、方式交付全部货物并承担运输费用。",
             "第三条 乙方应当按照本合同约定的时间、地点、方式交付全部货物。"),
        ):
            check("闸⑥鉴别力：合法%s（合规审查常规动作）不得被误拦" % _tag6,
                  not _rm.spec_truncation_violations(
                      {"clauses": [{"heading": "x", "original": _o6, "revised": _v6}]}),
                  "假红：合法%s被拦" % _tag6)

        # 闸⑥鉴别力（反向）：轻度截断（ratio 0.63）必须被拦——
        # 旧判据只看长度比，落在 0.5–0.7 区间不拦，实测两闸皆放行，
        # 而 splice 确实把条款尾巴吃掉了。新判据靠**前缀性**补上这个漏报。
        _prefix_trunc6 = {"clauses": [
            {"heading": "x", "original": "1.4 乙方所服务的客户，详见附件三。",
             "revised": "1.5 乙方所服务的客户"}]}
        check("闸⑥鉴别力（反向）：轻度截断（改后是原文前缀，尾巴会被吃掉）必须被拦",
              bool(_rm.spec_truncation_violations(_prefix_trunc6)),
              "漏报：轻度截断未被拦")

        # 闸⑥鉴别力（反向）：纯序号变更不得被拦（正文一字未动）
        _pure_num6 = {"clauses": [
            {"heading": "x", "original": "1.4 乙方所服务的客户，详见附件三。",
             "revised": "1.5 乙方所服务的客户，详见附件三。"}]}
        check("闸⑥鉴别力（反向）：纯序号变更（正文未动）不得被误拦",
              not _rm.spec_truncation_violations(_pure_num6),
              "误报：纯序号变更被拦")

        # 反向注入实测：把 splice 换成「长度比」旧判据 → 未改动原文整段丢失必须复现
        _fake2 = _ty.ModuleType("_fake_splice")
        _fake2._rev_splice = lambda cur, o, v, s, e: (
            v if len(v) >= len(cur) * 0.7 else cur[:s] + v + cur[e:])
        _cur2g = "1.4 乙方所服务的客户，详见附件三。乙方应按约定提供服务。"
        _bad2g = _fake2._rev_splice(_cur2g, "1.4 乙方所服务的客户",
                                    "1.5 甲方指定的客户，详见附件四、附件五。", 0, 12)
        check("反向注入（对照）：splice 改回旧的长度比判据 → 未改动原文整段丢失即复现",
              "乙方应按约定提供服务。" not in _bad2g,
              "对照组失效（旧判据未复现缺陷）：%r" % (_bad2g,))

        # 读合并体（入口＋完整规范）：revised 口径已搬到完整规范。
        _sk81 = _read_skill_full(os.path.join(os.path.dirname(HERE), "SKILL.md"))
        check("SKILL 口径：revised 必须给改后整段＋六道闸已写明",
              "改后整段" in _sk81 and "六道保真审计闸" in _sk81,
              "SKILL 缺口径")
    except Exception as e:                                     # noqa: BLE001
        check("修订形态闸与接受视图不变量自检", False, repr(e))

    # --- 3.82 法条库与核验链路咬合（2026-12-04）---
    print("\n[3.82] 法条库与核验链路咬合（收了就得读得到·款号不谎报）")
    try:
        import importlib.util as _ilu6
        _lvp = os.path.join(HERE, "legal-verify.py")
        _sp6 = _ilu6.spec_from_file_location("_lv_probe", _lvp)
        _lv = _ilu6.module_from_spec(_sp6)
        sys.modules["_lv_probe"] = _lv
        _sp6.loader.exec_module(_lv)
        _dbp = os.path.join(os.path.dirname(HERE), "core", "legal-articles.json")
        _db6 = json.loads(open(_dbp, encoding="utf-8").read())
        _laws6 = _db6.get("laws") or {}

        # 正向①：库中每一部法都必须能被 pick_law() 识别（**收了等于没收**的防线）
        _unrec6 = [ln for ln in sorted(_laws6.keys())
                   if _lv.pick_law(ln) != ln]
        check("法条库咬合：库中每部法都能被 pick_law() 识别（引用核验不静默跳过）",
              not _unrec6,
              "识别不了/归一错：%s" % ("、".join(_unrec6[:6]) or ""))

        # 正向②：2026-12-04 真实缺陷——两部新入库的法律曾未登记进法名表，
        # 引用被**静默跳过**（不报错、不进核验表）。此处必须能检出。
        _cites6 = _lv.extract_cites(
            "《企业所得税法》第28条第2款，国家需要重点扶持的高新技术企业，减按15％的税率征收企业所得税。"
            "《行政处罚法》第63条。")
        _got6 = {(c["law"], c["no"]) for c in _cites6}
        check("法条库咬合：新入库的《企业所得税法》《行政处罚法》引用必须进核验（不得静默跳过）",
              ("企业所得税法", "28") in _got6 and ("行政处罚法", "63") in _got6,
              "检出：%s" % (sorted(_got6),))

        # 正向③：款号必须被抓住（否则「第99款」会被读成「款号也核过了」）
        _k6 = _cites6[0].get("kuan") if _cites6 else None
        check("款号粒度：引述里的「第X款」必须被抽出（不能静默丢弃）",
              _k6 == 2, "kuan=%r" % (_k6,))

        # 正向④：核验表须**如实标注**款号未逐款比对（不发明第五档，只说清核到哪一层）
        _rows6 = _lv.verify(_cites6, _db6)
        _r28 = [r for r in _rows6 if r["law"] == "企业所得税法"]
        _note6 = (_r28[0].get("note") or "") if _r28 else ""
        check("款号粒度：核验表须标注「未逐款比对」（不把核到条说成核到款）",
              ("未逐款比对" in _note6) and ("第2款" in _note6),
              "note=%r" % (_note6[:120],))

        # 正向⑤：没有款号的引用不得被误加款号提示（防过度标注）
        _plain6 = _lv.verify(_lv.extract_cites("《民法典》第585条。"), _db6)
        _note6b = (_plain6[0].get("note") or "") if _plain6 else ""
        check("款号粒度：无款号引用不得被误标款号提示（防过度标注）",
              "未逐款比对" not in _note6b, "误标：%r" % (_note6b[:100],))

        # 反向注入：把两部法的登记从法名表里摘掉 → 上面两条必须失败（证明它们真在拦）
        _raw6 = open(_lvp, encoding="utf-8").read()
        _stripped6 = _raw6.replace(
            '    ("中华人民共和国企业所得税法", "企业所得税法",\n'
            '     ("企业所得税法", "企业所得税")),\n', "")
        _stripped6 = _stripped6.replace(
            '    ("中华人民共和国行政处罚法", "行政处罚法", ("行政处罚法",)),\n', "")
        check("反向注入（构造）：能从法名表摘掉两部法（缺陷态造得出来）",
              len(_stripped6) < len(_raw6),
              "未能构造出缺陷态：登记写法与预期不符")

        # 反向注入实测：缺陷态下（法名表缺登记）该部法的引用**确实检不出**——
        # 这正是 2026-12-04 的真实故障形态：静默跳过，不报错。
        import types as _ty6
        _fake6 = _ty6.ModuleType("_fake_lv")
        _fake6.pick_law = lambda n: None
        _fake_cites6 = []
        for _m in _lv.CITE_RE.finditer("《企业所得税法》第28条。"):
            _raw_n, _num_n = _m.group(1), _m.group(2)
            _law_n = _fake6.pick_law(_raw_n)
            _no_n = _lv.parse_no(_num_n, _m.group(3))
            if not _law_n or not _no_n:
                continue
            _fake_cites6.append((_law_n, _no_n))
        check("反向注入（对照）：法名表缺登记时该部法引用**一条都检不出**（静默跳过）",
              not _fake_cites6,
              "对照组失效：缺陷态下仍检出了 %s" % (_fake_cites6,))
        check("反向注入（对照）：正常态下同一句能检出（证明对照组有效）",
              any(c["law"] == "企业所得税法" for c in _cites6),
              "对照组失效")

        # 门禁接线：新闸必须在位（库与脚本的接缝检查）
        _g6 = open(os.path.join(HERE, "check.py"), encoding="utf-8").read()
        check("门禁接线：「库中每部法都必须能被核验链路识别」这道闸已挂在 check.py 上",
              "check_legal_db_names_reachable" in _g6
              and "check_legal_db_names_reachable()" in _g6,
              "门禁未接线")

        # 版本警示：pending.note 里的关键警告必须带进核验表。
        # **只说「跨该日期须注明版本」是不够的**——《网络安全法》条号已大幅后移，
        # 按 2016 版条号引现行法会指到别的条文去；风险写在 note 里，输出一句
        # 「须注明版本」等于把风险说没了（2026-12-04 独立审查实证）。
        _db6b = json.loads(open(_dbp, encoding="utf-8").read())
        _pend6 = []
        for _ln, _mm in (_db6b.get("meta") or {}).items():
            _pn6 = (_mm.get("pending") or {}).get("note") or ""
            if _pn6:
                _pend6.append((_ln, _pn6))
        _miss6 = []
        for _ln, _pn6 in _pend6:
            _one6 = _lv.verify(_lv.extract_cites("《%s》第1条。" % _ln), _db6b)
            _nt6 = (_one6[0].get("note") or "") if _one6 else ""
            if _pn6.strip("*")[:24] not in _nt6:
                _miss6.append(_ln)
        check("版本警示：pending.note 里的关键警告必须带进核验表（不得只说「须注明版本」）",
              not _miss6,
              "未带出的法：%s" % ("、".join(_miss6) or ""))

        # 版本警示：pending.note 不得写「条号基本未动」这类与事实相反的话。
        # 《网络安全法》2025-10-28 修正实际大幅后移条号（旧四十→新四十二等），
        # 旧 note 写「条号基本未动」会直接误导使用者按旧条号引现行法。
        _bad6 = []
        for _ln, _mm in (_db6b.get("meta") or {}).items():
            _pn6 = (_mm.get("pending") or {}).get("note") or ""
            if "条号基本未动" in _pn6:
                _bad6.append(_ln)
        check("版本警示：pending.note 不得出现「条号基本未动」等与事实相反的表述",
              not _bad6,
              "仍写「条号基本未动」的法：%s" % ("、".join(_bad6) or ""))
    except Exception as e:                                     # noqa: BLE001
        check("法条库与核验链路咬合自检", False, repr(e))

    # --- 3.83 《现行有效法律目录》清单（2026-12-04 收录）---
    print("\n[3.83] 现行有效法律目录清单（全国全景·与库内条文库是两件事）")
    try:
        _dbp83 = os.path.join(os.path.dirname(HERE), "core", "legal-articles.json")
        _db83 = json.loads(open(_dbp83, encoding="utf-8").read())
        _cat83 = _db83.get("_现行有效法律目录") or {}

        # 正向①：目录必须在库里，且带统计时间（不标统计时间＝不知道它反映到哪一天）
        check("目录清单：库顶层须有《现行有效法律目录》且标注统计时间",
              bool(_cat83) and bool((_cat83.get("统计时间") or "").strip()),
              "目录缺失或缺统计时间：%r" % (list(_cat83.keys())[:6],))

        # 正向②：件数自洽——分部门合计 ＝ 总件数 ＝ 306
        _sum83 = sum((d.get("件数") or 0) for d in (_cat83.get("部门") or []))
        check("目录清单：分部门件数合计须等于总件数（306）",
              _cat83.get("总件数") == 306 and _sum83 == 306,
              "总件数 %r，分部门合计 %r" % (_cat83.get("总件数"), _sum83))

        # 正向③：每个部门的实收条目数 ＝ 声明条目数（缺一条即漏解析）
        _bad83 = []
        for _d83 in (_cat83.get("部门") or []):
            _it83 = _d83.get("条目") or []
            _dec83 = _d83.get("条目数")
            if not isinstance(_dec83, int):
                _dec83 = len(_it83)
            if len(_it83) != _dec83:
                _bad83.append("%s(声明%d/实收%d)" % (_d83.get("部门"), _dec83, len(_it83)))
        check("目录清单：各部门实收条目数须等于声明条目数",
              not _bad83, "不符：%s" % ("；".join(_bad83[:4]) or ""))

        # 正向④：**目录与库内条文库是两件事**——最要紧的一条。
        # 目录 306 部法、库内 22 部法，若把两者混同，使用者会以为
        # 「没列进目录 ＝ 该法无效」「库外 ＝ 不存在」，会致误删引用。
        _cmp83 = (_cat83.get("与本库已收录条文的对照") or {})
        _txt83 = json.dumps(_cat83, ensure_ascii=False)
        check("目录清单：须显式声明「目录是现行有效全景、库内是已收录条文」两件事",
              ("不表示该法无效或不存在" in _txt83)
              and ("已收录" in _txt83),
              "口径声明缺失")
        check("目录清单：须给出目录与库内已收录法数的对照（便于判读）",
              isinstance(_cmp83.get("本库已收录部法数"), int)
              and _cmp83.get("本库已收录部法数") == len(_db83.get("laws") or {}),
              "对照缺失或与实际不符：%r" % (_cmp83.get("本库已收录部法数"),))

        # 正向⑤：每条须有名称且含汉字（空名＝解析事故的直接症状）
        _noname83 = []
        for _d83 in (_cat83.get("部门") or []):
            for _it83 in (_d83.get("条目") or []):
                _n83 = (_it83.get("名称") or "").strip()
                if not _n83 or not re.search(r"[一-鿿]", _n83):
                    _noname83.append("%s第%s条" % (_d83.get("部门"), _it83.get("序号")))
        check("目录清单：每条须有名称且含汉字",
              not _noname83, "空名/无汉字：%s" % ("；".join(_noname83[:4]) or ""))

        # 正向⑥：同名不同版本不算重复（5 个「宪法修正案」本就同名，年份不同）
        _keys83 = []
        for _d83 in (_cat83.get("部门") or []):
            for _it83 in (_d83.get("条目") or []):
                _keys83.append(((_it83.get("名称") or "").strip(),
                                (_it83.get("版本说明") or "").strip()))
        _dup83 = [k for k, c in Counter(_keys83).items() if c > 1]
        check("目录清单：不得有同名同版本的重复条目（同名不同版本不算）",
              not _dup83, "重复：%s" % ("；".join(str(x) for x in _dup83[:3]) or ""))

        # 门禁接线：新闸必须挂在 check.py 上（不然目录被改坏无人拦）
        _g83 = open(os.path.join(HERE, "check.py"), encoding="utf-8").read()
        check("门禁接线：「现行有效法律目录清单自洽」这道闸已挂在 check.py 上",
              "check_legal_catalog" in _g83 and "check_legal_catalog()" in _g83,
              "门禁未接线")

        # 反向注入：把目录改坏 → 门禁必须报错（证明这道闸真在拦，不是恒真）。
        # **不碰真库文件**：复制一份到临时目录，改坏后让门禁的判据函数跑这份副本。
        import tempfile as _tf83
        _tmp83 = _tf83.mkdtemp(prefix="cat_probe_")
        _copy83 = os.path.join(_tmp83, "legal-articles.json")
        _broken83 = json.loads(open(_dbp83, encoding="utf-8").read())
        _broken83["_现行有效法律目录"]["总件数"] = 300      # 破坏：合计对不上
        _broken83["_现行有效法律目录"]["部门"][1]["条目"].pop()  # 破坏：少一条
        json.dump(_broken83, open(_copy83, "w", encoding="utf-8"), ensure_ascii=False)
        # 直接跑门禁看它是否报错（用真库跑一次作为对照）
        _r_ok83 = run([PY, os.path.join(HERE, "check.py")])
        _ok83 = "[E]" not in (_r_ok83.stdout or "") and (_r_ok83.returncode == 0)
        check("反向注入（对照）：真库跑门禁零错误（证明对照组有效）",
              _ok83, "退出码 %s" % (_r_ok83.returncode,))
        _broken_ok83 = False
        try:
            import importlib.util as _ilu83
            _sp83 = _ilu83.spec_from_file_location("_ck83", os.path.join(HERE, "check.py"))
            _ck83 = _ilu83.module_from_spec(_sp83)
            sys.modules["_ck83"] = _ck83
            _sp83.loader.exec_module(_ck83)
            _errs83 = []
            _orig_err83 = _ck83.err
            _ck83.err = lambda m: _errs83.append(m)
            # **把坏副本的路径直接喂给门禁**（走 db_path 参数）。
            # 早前这里改的是 `_ck83.ROOT`，但门禁拼的是 ROOT/core/legal-articles.json，
            # 而坏副本写在临时目录**根**下——路径根本对不上，函数在「文件不存在」
            # 处静默 return 了，注入等于没注入（失败项「改坏后门禁未报错：[]」）。
            # **教训**：反向注入的桩必须落在门禁**真正会去读**的那个路径上，
            # 否则「未报错」既可能是判据不灵，也可能是压根没读到坏数据——不可区分。
            _ck83.check_legal_catalog(db_path=_copy83)
            _ck83.err = _orig_err83
            _broken_ok83 = bool(_errs83)
        except Exception as e:                                 # noqa: BLE001
            _broken_ok83 = False
            _errs83 = [repr(e)]
        check("反向注入：目录被改坏（总件数造假＋少一条）时门禁必须报错",
              _broken_ok83,
              "改坏后门禁未报错：%r" % (globals().get("_errs83", [])[:2],))
        try:
            import shutil as _sh83
            _sh83.rmtree(_tmp83, ignore_errors=True)
        except Exception:                                       # noqa: BLE001
            pass
    except Exception as e:                                     # noqa: BLE001
        check("现行有效法律目录清单自检", False, repr(e))

    # --- 3.84 法规库 30 天更新提醒（只提醒，不自动更新）---
    print("\n[3.84] 法规库更新提醒（30 天一轮 · 每天最多 3 次 · 只提醒不自动更新）")
    try:
        import datetime as _dt84
        import tempfile as _tf84
        _up84 = os.path.join(HERE, "update-notice.py")
        check("更新提醒脚本在位（30 天提醒的载体）",
              os.path.exists(_up84), "缺 scripts/update-notice.py")
        if not os.path.exists(_up84):
            raise RuntimeError("脚本不在，后面的用例无从谈起")

        # 离线自检（判据本身能跑，不是摆设）
        _r84 = run([PY, _up84, "--self-test"])
        check("更新提醒脚本离线自检全过",
              _r84.returncode == 0 and "自检通过" in (_r84.stdout or ""),
              head_lines(_r84.stdout))

        # E0 离线：打开技能这个动作不得悄悄发出请求
        _src84 = open(_up84, encoding="utf-8").read()
        check("更新提醒脚本须 E0 离线（判定只需本机日期与状态）",
              re.search(r"^#[ \t]*net-tier:[ \t]*E0\b", _src84, re.M) is not None
              and re.search(r"import\s+(requests|urllib|socket|http)\b", _src84) is None,
              "档位标注或联网路径异常")

        _sd84 = _tf84.mkdtemp(prefix="un84_")
        _sp84 = os.path.join(_sd84, "state.json")

        def _w84(st):
            json.dump(st, open(_sp84, "w", encoding="utf-8"), ensure_ascii=False)

        def _r84st():
            return json.loads(open(_sp84, encoding="utf-8").read())

        def _due84():
            """把状态拨成「已到期、今日计数 0」——每次测新分支前都拨一次。"""
            st = _r84st()
            st["due_date"] = "2020-01-01"
            st["notice_date"] = "2000-01-01"
            st["notice_count"] = 0
            st["snooze_until"] = None
            _w84(st)

        # ① 首启：写下首启日作为 30 天基准，且**不提醒**（30 天没到就闭嘴）
        _r = run([PY, _up84, "--state-path", _sp84])
        check("首启不提醒（30 天没到，闭嘴）",
              _r.returncode == 0 and "REMIND=0" in (_r.stdout or ""),
              tail_line(_r.stdout))
        _st = _r84st()
        check("首启须写下首启日作为 30 天基准", bool(_st.get("install_date")), "缺 install_date")

        # ② 到期：提醒，且三个选项齐整、须写明「不会自动更新」
        _due84()
        _r = run([PY, _up84, "--state-path", _sp84])
        _o84 = _r.stdout or ""
        check("到期须提醒，且三个选项齐整",
              "REMIND=1" in _o84
              and "好的，马上更新" in _o84 and "暂停，稍后更新" in _o84 and "知道了，但不更新" in _o84,
              tail_line(_o84))
        check("提醒卡须写明「不会自动更新」（提醒≠自动改库）",
              "不会自动更新" in _o84, tail_line(_o84))

        # ③ 每天最多 3 次：连跑 4 次，恰好提醒 3 次
        _due84()
        _cnt84 = 0
        for _i in range(4):
            _rr = run([PY, _up84, "--state-path", _sp84])
            if "REMIND=1" in (_rr.stdout or ""):
                _cnt84 += 1
        check("每天最多提醒 3 次（第 4 次必须静默）", _cnt84 == 3, "实测提醒 %d 次" % _cnt84)

        # ④ 选项 2「暂停，稍后更新」→ 当天不再提醒
        _due84()
        run([PY, _up84, "--state-path", _sp84, "--choose", "2"])
        _r = run([PY, _up84, "--state-path", _sp84])
        check("选项 2（暂停，稍后更新）→ 当天不再提醒",
              "REMIND=0" in (_r.stdout or ""), tail_line(_r.stdout))

        # ⑤ 选项 3「知道了，但不更新」→ 本轮周期内不再提醒，到期日顺延 30 天
        _due84()
        run([PY, _up84, "--state-path", _sp84, "--choose", "3"])
        _st3 = _r84st()
        check("选项 3（知道了，但不更新）→ 到期日顺延 30 天",
              _st3.get("due_date") == "2020-01-31", "实得 %r" % _st3.get("due_date"))
        _r = run([PY, _up84, "--state-path", _sp84])
        check("选项 3 → 本轮周期内不再提醒",
              "REMIND=0" in (_r.stdout or ""), tail_line(_r.stdout))

        # ⑥ 选项 1「好的，马上更新」→ 提示换库后重置计时
        _due84()
        _r = run([PY, _up84, "--state-path", _sp84, "--choose", "1"])
        check("选项 1（好的，马上更新）→ 提示换库后跑 --mark-updated",
              "--mark-updated" in (_r.stdout or ""), tail_line(_r.stdout))

        # ⑦ 换库后：到期日重置为「今天 + 30 天」
        run([PY, _up84, "--state-path", _sp84, "--mark-updated"])
        _exp84 = (_dt84.date.today() + _dt84.timedelta(days=30)).isoformat()
        check("换库后到期日重置为「今天 + 30 天」",
              _r84st().get("due_date") == _exp84,
              "实得 %r，期望 %r" % (_r84st().get("due_date"), _exp84))

        # ⑧ **默认路径分支**（不传 --state-path）：实测首跑才暴露过元组解包漏掉，
        #    冒烟此前一律传参、这条分支零覆盖——「只测了带参路径」不等于「测过」。
        #    用 DOC_REVIEW_BASE 把工作根目录指到临时目录，避免污染真实工作区。
        _env84 = dict(os.environ)
        _env84["DOC_REVIEW_BASE"] = _sd84
        try:
            _rp = subprocess.run([PY, _up84], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace",
                                 env=_env84, timeout=120)
            _dp = os.path.join(_sd84, ".legal-update-state.json")
            check("默认路径分支可跑通（不传 --state-path，靠工作根目录定位状态文件）",
                  _rp.returncode == 0 and "REMIND=" in (_rp.stdout or "")
                  and os.path.exists(_dp),
                  "退出 %s；%s" % (_rp.returncode, tail_line((_rp.stdout or "") + (_rp.stderr or ""))))
        except Exception as e:                                 # noqa: BLE001
            check("默认路径分支可跑通", False, repr(e))

        shutil.rmtree(_sd84, ignore_errors=True)
    except Exception as e:                                     # noqa: BLE001
        check("法规库更新提醒自检", False, repr(e))

    # --- 3.85 菜单触发词与乱输入兜底（文档层契约 · 含反向注入）---
    print("\n[3.85] 菜单触发词与乱输入兜底（打开技能只显示菜单）")
    try:
        import importlib.util as _ilu85
        import tempfile as _tf85

        _g85 = open(os.path.join(HERE, "check.py"), encoding="utf-8").read()
        check("门禁接线：菜单触发词与更新提醒两道闸已挂在 check.py 上",
              "check_menu_triggers" in _g85 and "check_menu_triggers()" in _g85
              and "check_update_notice" in _g85 and "check_update_notice()" in _g85,
              "门禁未接线")

        _sp85 = _ilu85.spec_from_file_location("_ck85", os.path.join(HERE, "check.py"))
        _ck85 = _ilu85.module_from_spec(_sp85)
        sys.modules["_ck85"] = _ck85
        _sp85.loader.exec_module(_ck85)

        def _gate85(root_dir, fn_name):
            """在给定根目录上跑某道门禁，返回错误列表。

            **注入的桩必须落在门禁真正会读的位置上**（3.83 踩过这个坑）：
            门禁读 `ROOT/SKILL.md` 与 `HERE/update-notice.py`，
            所以临时目录里要摆成同样的形状，再把 ROOT／HERE 指过去。
            """
            errs = []
            orig_err = _ck85.err
            _ck85.err = lambda m: errs.append(m)
            old_root, old_here = _ck85.ROOT, _ck85.HERE
            _ck85.ROOT = root_dir
            _ck85.HERE = os.path.join(root_dir, "scripts")
            try:
                getattr(_ck85, fn_name)()
            finally:
                _ck85.ROOT, _ck85.HERE = old_root, old_here
                _ck85.err = orig_err
            return errs

        _real_root = os.path.dirname(HERE)

        def _mk85(bad_skill=None, bad_script=None):
            """摆一个临时根目录：好副本打底，要注入坏的就换掉。"""
            d = _tf85.mkdtemp(prefix="menu85_")
            os.makedirs(os.path.join(d, "scripts"), exist_ok=True)
            shutil.copy(os.path.join(_real_root, "SKILL.md"), os.path.join(d, "SKILL.md"))
            # 入口瘦身后 check_menu_triggers 读「入口＋完整规范」合并体：
            # 临时根必须带上 full-spec.md，否则守卫看到的是残缺文本 → 对照组误报。
            _fs85 = os.path.join(_real_root, "references", "full-spec.md")
            if os.path.exists(_fs85):
                os.makedirs(os.path.join(d, "references"), exist_ok=True)
                shutil.copy(_fs85, os.path.join(d, "references", "full-spec.md"))
            shutil.copy(os.path.join(HERE, "update-notice.py"),
                        os.path.join(d, "scripts", "update-notice.py"))
            # _config.py 一并复制：脚本要 import 它，缺了会让**自检跑不起来**，
            # 报错原因变成「环境缺失」而不是「目标判据被破坏」——那样的反向注入证明不了什么。
            shutil.copy(os.path.join(HERE, "_config.py"),
                        os.path.join(d, "scripts", "_config.py"))
            if bad_skill:
                # 注入函数作用于「入口＋完整规范」两份：锚点在哪份就改哪份。
                # 入口瘦身后「不自动更新」「menu 触发词」等口径句已搬进 full-spec.md，
                # 只改 SKILL.md 的话，守卫读的合并体（入口+full-spec）里那句还在 → 注入无效。
                for rel in ("SKILL.md", os.path.join("references", "full-spec.md")):
                    p = os.path.join(d, rel)
                    if not os.path.exists(p):
                        continue
                    txt = open(p, encoding="utf-8").read()
                    new = bad_skill(txt)
                    if new != txt:
                        open(p, "w", encoding="utf-8").write(new)
            if bad_script:
                p = os.path.join(d, "scripts", "update-notice.py")
                txt = open(p, encoding="utf-8").read()
                txt = bad_script(txt)
                open(p, "w", encoding="utf-8").write(txt)
            return d

        # 对照组：真文件跑两道闸必须零错误（否则下面的反向注入说明不了问题）
        _ok85 = (not _gate85(_real_root, "check_menu_triggers")) and \
                (not _gate85(_real_root, "check_update_notice"))
        check("反向注入（对照）：真文件跑两道新闸零错误（证明对照组有效）", _ok85, "真文件也报错了")

        # 反向注入①：把「?」塞回 README 组 → 菜单闸必须报错
        def _bad_q85(txt):
            out = []
            for line in txt.splitlines():
                if "README.md" in line and line.strip().startswith("|") and "?" not in line:
                    out.append(line.rstrip() + " ／ **?**")
                else:
                    out.append(line)
            return "\n".join(out) + "\n"

        _d85 = _mk85(bad_skill=_bad_q85)
        _e85 = _gate85(_d85, "check_menu_triggers")
        check("反向注入①：把「?」塞回 README 组 → 菜单闸必须报错",
              bool(_e85), "未报错：%r" % (_e85[:2],))
        shutil.rmtree(_d85, ignore_errors=True)

        # 反向注入②：删掉乱输入兜底条款 → 菜单闸必须报错
        def _bad_red85(txt):
            return txt.replace("乱输入时的红线", "乱输入的处理")

        _d85 = _mk85(bad_skill=_bad_red85)
        _e85 = _gate85(_d85, "check_menu_triggers")
        check("反向注入②：删掉乱输入兜底条款 → 菜单闸必须报错",
              bool(_e85), "未报错：%r" % (_e85[:2],))
        shutil.rmtree(_d85, ignore_errors=True)

        # 反向注入③：删掉「menu」触发词（只留一处）→ 菜单闸必须报错
        def _bad_menu85(txt):
            return txt.replace("menu", "MENU85")

        _d85 = _mk85(bad_skill=_bad_menu85)
        _e85 = _gate85(_d85, "check_menu_triggers")
        check("反向注入③：删掉「menu」触发词 → 菜单闸必须报错",
              bool(_e85), "未报错：%r" % (_e85[:2],))
        shutil.rmtree(_d85, ignore_errors=True)

        # 反向注入④：把每日上限改成 5 次 → 更新提醒闸必须报错
        def _bad_cap85(txt):
            return txt.replace("MAX_DAILY_NOTICES = 3", "MAX_DAILY_NOTICES = 5")

        _d85 = _mk85(bad_script=_bad_cap85)
        _e85 = _gate85(_d85, "check_update_notice")
        check("反向注入④：把每日上限改成 5 次 → 更新提醒闸必须报错",
              bool(_e85), "未报错：%r" % (_e85[:2],))
        shutil.rmtree(_d85, ignore_errors=True)

        # 反向注入⑤：把周期改成 7 天 → 更新提醒闸必须报错
        def _bad_cycle85(txt):
            return txt.replace("CYCLE_DAYS = 30", "CYCLE_DAYS = 7")

        _d85 = _mk85(bad_script=_bad_cycle85)
        _e85 = _gate85(_d85, "check_update_notice")
        check("反向注入⑤：把更新周期改成 7 天 → 更新提醒闸必须报错",
              bool(_e85), "未报错：%r" % (_e85[:2],))
        shutil.rmtree(_d85, ignore_errors=True)

        # 反向注入⑥：删掉「不自动更新」口径 → 更新提醒闸必须报错
        def _bad_auto85(txt):
            return txt.replace("不自动更新", "自动处理")

        _d85 = _mk85(bad_skill=_bad_auto85)
        _e85 = _gate85(_d85, "check_update_notice")
        check("反向注入⑥：删掉「不自动更新」口径 → 更新提醒闸必须报错",
              bool(_e85), "未报错：%r" % (_e85[:2],))
        shutil.rmtree(_d85, ignore_errors=True)
    except Exception as e:                                     # noqa: BLE001
        check("菜单触发词自检", False, repr(e))

    print("\n[3.86] 解析链与修订引擎两处边界修复（REVIEW-2026-12-04-01 遗留项）")
    try:
        import importlib.util as _ilu86

        # ① _TAIL_NOISE 词尾约束：正文级长句里的「相关附件」不得被当页面构件砍掉
        _lp86 = _ilu86.spec_from_file_location("_lp86", os.path.join(HERE, "legal-parse.py"))
        _lp86m = _ilu86.module_from_spec(_lp86)
        sys.modules["_lp86"] = _lp86m
        _lp86.loader.exec_module(_lp86m)

        _txt86 = "当事人申请行政处罚的，应当提交相关附件。行政机关应当自受理之日起七日内作出处理决定。"
        check("①-1 正文里的「相关附件」不被砍掉（词尾约束生效）",
              _lp86m.strip_tail_noise(_txt86) == _txt86,
              "砍后 %r" % _lp86m.strip_tail_noise(_txt86)[:40])
        _txt86b = "当事人应当提交相关附件，逾期视为放弃。"
        check("①-2 正文里的「相关附件，」不被砍掉",
              _lp86m.strip_tail_noise(_txt86b) == _txt86b,
              "砍后 %r" % _lp86m.strip_tail_noise(_txt86b)[:40])
        _txt86c = "本条规定详见正文内容说明部分。相关附件：某某文件.pdf"
        check("①-3 页面构件「相关附件：xxx.pdf」仍被砍掉（修复不能丢原能力）",
              _lp86m.strip_tail_noise(_txt86c) != _txt86c,
              "砍后 %r" % _lp86m.strip_tail_noise(_txt86c))
        _txt86d = "本条内容详见正文说明部分。附件名称：附表一"
        check("①-4 页面构件「附件名称：附表一」仍被砍掉",
              _lp86m.strip_tail_noise(_txt86d) != _txt86d,
              "砍后 %r" % _lp86m.strip_tail_noise(_txt86d))

        # 全库回归：906 条零变化
        _db86 = json.loads(open(os.path.join(os.path.dirname(HERE), "core",
                                            "legal-articles.json"), encoding="utf-8").read())
        _hit86 = 0
        _tot86 = 0
        for _law, _arts in (_db86.get("laws") or {}).items():
            for _no, _a in _arts.items():
                _t = _a.get("text", "")
                _tot86 += 1
                if _lp86m.strip_tail_noise(_t) != _t:
                    _hit86 += 1
        check("①-5 全库回归：%d 条法条被砍 0 条" % _tot86,
              _hit86 == 0, "命中 %d 条" % _hit86)

        # ② _rev_find_span 组合字符边界：整串 NFKC 与逐字 NFKC 长度不等处不得取错 span
        _rm86 = _ilu86.spec_from_file_location("_rm86", os.path.join(HERE, "revision-engine.py"))
        _rm86m = _ilu86.module_from_spec(_rm86)
        sys.modules["_rm86"] = _rm86m
        _rm86.loader.exec_module(_rm86m)

        # 'é' = 'e' + U+0301（组合字符）：整串 NFKC 合成 1 字，逐字 NFKC 是 2 字
        _cur86 = "第三条 甲方应当履行义务" + "é"
        _s86, _e86 = _rm86m._rev_find_span(_cur86, "第三条 甲方应当履行义务")
        check("②-1 组合字符在尾部：span 正确（不得整体右移一位）",
              (_s86, _e86) == (0, 12), "实得 (%s, %s)，期望 (0, 12)" % (_s86, _e86))
        _cur86b = "第二条 é 责任"
        _s86b, _e86b = _rm86m._rev_find_span(_cur86b, "第二条")
        check("②-2 组合字符在中间：span 正确",
              (_s86b, _e86b) == (0, 3), "实得 (%s, %s)，期望 (0, 3)" % (_s86b, _e86b))

        # 原有归一化能力不得退（全角／多空格／全角空格）
        _norm_ok86 = True
        _norm_bad86 = []
        for _c, _o in [("第三条  甲方应当履行义务", "第三条甲方应当履行义务"),
                       ("第三条：甲方应当履行义务", "第三条:甲方应当履行义务"),
                       ("　第三条　甲方应当履行义务　", "第三条甲方应当履行义务")]:
            _s, _e = _rm86m._rev_find_span(_c, _o)
            _g = _c[_s:_e] if _s >= 0 else None
            if _g is None or _rm86m._rev_norm(_g) != _rm86m._rev_norm(_o):
                _norm_ok86 = False
                _norm_bad86.append("%r → %r" % (_c[:12], _g))
        check("②-3 原有归一化能力不退（全角/多空格/全角空格）",
              _norm_ok86, "；".join(_norm_bad86) or "全过")

        # 找不到时必须返回 (-1,-1)，不得返回错 span（宁可漏改，不可改错）
        _s86c, _e86c = _rm86m._rev_find_span("第三条 甲方应当履行义务", "完全不相关的文字")
        check("②-4 未命中返回 (-1,-1)（不返回错 span）",
              (_s86c, _e86c) == (-1, -1), "实得 (%s, %s)" % (_s86c, _e86c))

        # ③ 闸④反面漏报的边界声明必须在位（注释已补，防被后人当万能闸）
        _rev_src86 = open(os.path.join(HERE, "revision-engine.py"), encoding="utf-8").read()
        check("③-1 闸④有「本闸抓不到什么」边界声明",
              "本闸抓不到什么" in _rev_src86,
              "第 %d 行" % (_rev_src86[:_rev_src86.find("本闸抓不到什么")].count("\n") + 1)
              if "本闸抓不到什么" in _rev_src86 else "未找到")
        check("③-2 闸⑤有「口径二抓不到什么」边界声明（写法对齐）",
              "口径二抓不到什么" in _rev_src86,
              "第 %d 行" % (_rev_src86[:_rev_src86.find("口径二抓不到什么")].count("\n") + 1)
              if "口径二抓不到什么" in _rev_src86 else "未找到")
    except Exception as e:                                     # noqa: BLE001
        check("解析链与修订引擎边界自检", False, repr(e))

    print("\n[3.5] 版本与依赖")
    try:
        v = run([PY, os.path.join(HERE, "version.py")])
        check("version.py 版本身份证（含版本号与规模）",
              v.returncode == 0 and "v3." in (v.stdout or ""), head_lines(v.stdout))
        me = os.path.dirname(HERE)          # 与自身比对：应判「已是最新版」
        c = run([PY, os.path.join(HERE, "version.py"), "--check", me])
        check("version.py --check 自身（应判已是最新）",
              c.returncode == 0 and "已是最新版" in (c.stdout or ""), head_lines(c.stdout))
        g = run([PY, os.path.join(HERE, "detect-tools.py"), "--install-guide"])
        check("detect-tools.py --install-guide 可执行（只给命令、不代装）",
              g.returncode == 0, tail_line(g.stdout))
        # 联网边界：默认配置下 --notice 必须零请求、零输出、退 0
        cfg_p = os.path.join(HERE, "config.json")
        cfg = json.loads(open(cfg_p, encoding="utf-8").read())
        gate = ((cfg.get("update") or {}).get("check_online_by_default"))
        check("联网边界：config.json 出厂默认关闭在线检查（check_online_by_default=false）",
              gate is False, "实为 %r" % (gate,))
        n = run([PY, os.path.join(HERE, "version.py"), "--notice"])
        check("联网边界：默认配置下 version.py --notice 零输出、退 0（不发任何请求）",
              n.returncode == 0 and not (n.stdout or "").strip(),
              "退出码 %s，输出 %r" % (n.returncode, (n.stdout or "")[:80]))
        # ── 安全引擎：联网按「**数据出域**」分四档（第 26 条）──────────────────
        # 不再写「脚本全部不联网」——那是把**手段当目的**。红线是"文档不出域"，
        # 不是"没有 urllib"；一刀切会把「法规库失效巡检」一起废掉，而它不联网根本做不成。
        # 档位真源**只有一个**：每个脚本文件头那行 `# net-tier: En`。
        # check.py 与此处都从它派生，**谁都不另立清单**——两份清单必漂（第 12 条）。
        #   E0 接触文档 → 零网络库（唯一的一刀切，切在这里）｜E1 在线只读公开信息 → 须可关
        #   E2 不联网就用不成 → 须显式调用           ｜E3 门禁自检 → 自身不联网
        # 关键字集**故意用宽的**（不带 `import`）：与客户可复现的那条 grep 命令同口径。
        # 窄集（"import urllib"）会少命中一个文件——同一句话两套答案，正是"写死预期"的危险处。
        net_ks = ("requests", "urllib", "socket", "http.client", "aiohttp", "httpx",
                  "curl", "wget", "Invoke-WebRequest", "smtplib", "urlopen(")
        tier_re = re.compile(r"^#[ \t]*net-tier:[ \t]*(E[0-3])\b", re.M)
        # 行首匹配真正的 import 语句；检查器自持的关键字清单是行中间的字符串，不会自指命中。
        imp_re = re.compile(r"^[ \t]*(?:import|from)[ \t]+(?:urllib|requests|socket"
                            r"|http\.client|aiohttp|httpx|smtplib|ftplib|xmlrpc)\b", re.M)
        call_re = re.compile(r"urlopen\(|requests\.(?:get|post|put)\("
                             r"|socket\.(?:socket|create_connection)\("
                             r"|(?:PARSE|_PARSE|parse)\.fetch\(", re.M)
        tiers, srcs = {}, {}
        for fn in sorted(os.listdir(HERE)):
            if not fn.endswith(".py"):
                continue
            srcs[fn] = open(os.path.join(HERE, fn), encoding="utf-8").read()
            m = tier_re.search(srcs[fn])
            tiers[fn] = m.group(1) if m else None
        by = lambda t: sorted(n for n, v in tiers.items() if v == t)  # noqa: E731
        no_tag = sorted(n for n, t in tiers.items() if t is None)
        check("安全引擎：全部 %d 个脚本均已定档（新增脚本须先定档再入库）" % len(tiers),
              not no_tag, "缺标: %s" % ", ".join(no_tag))
        check("安全引擎：档位取值只许 E0—E3", set(tiers.values()) <= {"E0", "E1", "E2", "E3"},
              "非法: %s" % sorted(set(t for t in tiers.values() if t)))
        bad = [n for n in by("E0") if any(k in srcs[n] for k in net_ks)]
        check("安全引擎：E0 档（接触文档）%d 个脚本零网络库" % len(by("E0")),
              not bad, "越界: %s" % ", ".join(bad))
        # 判据反证（**不落盘**，直接喂样本）：证明上面那条不是"永远绿"
        check("安全引擎判据：E0 样本含 import socket 须被抓出（否则门禁形同虚设）",
              imp_re.search("import os\nimport socket\n") is not None)
        check("安全引擎判据：检查器自持的关键字清单不得被误判为 import（行首正则的自指防护）",
              imp_re.search('KS = ("import urllib", "import requests",)') is None)
        dead = [n for n in by("E1") + by("E2")
                if not (imp_re.search(srcs[n]) or call_re.search(srcs[n]))]
        check("安全引擎：E1／E2 档确实接有联网路径（档位不许是空头标签）", not dead,
              "无联网路径: %s" % ", ".join(dead))
        bad3 = [n for n in by("E3") if imp_re.search(srcs[n])]
        check("安全引擎：E3 档（门禁自检）只持关键字清单、不许真 import", not bad3,
              "真 import: %s" % ", ".join(bad3))
        # 反方向的假开关（2026-11-06 抓获）：E0 承诺零出网，却注册在线类开关——
        # legal-search.py 的 `--online` 就是这么假的：**只在未命中分支打印一段说明**，
        # 命中路径上被完全忽略。使用者打了它以为在联网，实际什么都没发生（25.3）。
        # 原作三条判据都在查 E1/E2 的**空头标签**，反方向一条都没看。
        # 须容得下 `add_argument("-o", "--online")` 这种惯用写法（复核指出的漏网形态）
        online_flag_re = re.compile(
            r"""add_argument\([^)\n]{0,120}?["']--(?:online|net|remote|fetch|download)\b""")
        fake = [n for n in by("E0") if online_flag_re.search(srcs[n])]
        check("安全引擎：E0 档不得注册在线类开关（标了离线却挂在线开关＝假开关）", not fake,
              "假开关: %s" % ", ".join(fake))
        check("安全引擎判据反证：E0 样本的 add_argument(\"--online\") 须被认出（否则这条永远绿）",
              online_flag_re.search('ap.add_argument("--online", action="store_true")') is not None)
        check("安全引擎判据反证：短旗＋长旗写法 add_argument(\"-o\", \"--online\") 也须被认出",
              online_flag_re.search('ap.add_argument("-o", "--online", action="store_true")') is not None)
        # 文档名单与代码自标逐档一致——25.2 的事故形态就是"文档一套、代码一套，无人比对"
        doc_t = {}
        for line in open(os.path.join(os.path.dirname(HERE), "SECURITY.md"), encoding="utf-8"):
            mm = re.match(r"[ \t]*(E[0-3])[ \t]*:[ \t]*([A-Za-z0-9_.\- ]+)$", line)
            if mm and all(x.endswith(".py") for x in mm.group(2).split()):
                doc_t[mm.group(1)] = sorted(mm.group(2).split())
        diff = [t for t in ("E0", "E1", "E2", "E3") if doc_t.get(t) != by(t)]
        check("安全引擎：SECURITY.md 档位名单与脚本自标逐档一致（文档不得与代码分家）",
              not diff, "不一致档位: %s" % ", ".join(diff))
        # ── 安全机制登记表（第 27 条）──────────────────────────────────────
        # 上面那组管"谁可以联网"，这组管"**承诺过的整套安全机制是不是真装上了**"。
        # 登记表只钉落点、不复制实现，故这里验的是**登记表自身的形状**：
        # 编号连续（漏登记会当场看出来）、每条都有判据或锚点（不许有空登记）。
        try:
            import importlib.util as _ilu
            _sp = _ilu.spec_from_file_location("_mx_probe", os.path.join(HERE, "check.py"))
            _m = _ilu.module_from_spec(_sp)
            _sp.loader.exec_module(_m)          # 只读其登记表，不跑 main（有 __main__ 守卫）
            _ids = [r[0] for r in _m.SEC_MATRIX]
            check("安全机制：登记表 %d 条在册、编号 M1—M%d 连续" % (len(_ids), len(_ids)),
                  _ids == ["M%d" % i for i in range(1, len(_ids) + 1)], "实测 %s" % _ids)
            _dead = [r[0] for r in _m.SEC_MATRIX if r[4] is None and not r[5]]
            check("安全机制：每条都有判据或锚点（不许有空登记）", not _dead, "空登记 %s" % _dead)
            _lay = {r[2] for r in _m.SEC_MATRIX}
            check("安全机制：三层类目齐全（数据层／产物层／代码层）",
                  _lay == {"数据层", "产物层", "代码层"}, "实测 %s" % sorted(_lay))
            # v3.23.4 复盘加固：锚点只给函数名＝守不住"函数里的检查被删光"
            _bare = [r[0] for r in _m.SEC_MATRIX
                     if r[5] and not (isinstance(r[5], tuple) and len(r[5]) == 2 and r[5][1])]
            check("安全机制：锚点型必须钉到判据行（只给函数名＝内容被删照样绿）",
                  not _bare, "裸锚点 %s" % _bare)
            # 咬合用单个关键词会被"词在别处"骗过（实测把「默认关」改成「可关」仍全绿）
            _solo = [r[0] for r in _m.SEC_MATRIX if not r[3] or len(r[3]) < 2]
            check("安全机制：文档咬合必须是词组（单个关键词会被「词在别处」骗过）",
                  not _solo, "单词条 %s" % _solo)
            _badst = [r[0] for r in _m.SEC_MATRIX if r[6] not in ("机械", "行为", "弱", "人工")]
            check("安全机制：强度字段须为四态之一（不许把弱的混进机械里报数）",
                  not _badst, "实测 %s" % _badst)
        except Exception as e:
            check("安全机制：登记表可加载（SEC_MATRIX 在位）", False, repr(e))
        # 每个脚本都在 import 前关掉字节码写入（否则被 import 时在技能目录留 .pyc）。
        # **判据取自 check.py 的 bytecode_leaks()，不在本文件另抄一份**：抄一份就是两个副本，
        # 实测过——本是同一条判据，一边改了另一边没改，两边各报各的"漏写"。
        leak = _m.bytecode_leaks()
        check("缓存防护：每个脚本在 import 前关闭字节码写入", not leak,
              "漏写: %s" % ", ".join(leak))
        # 两档项数守恒（v3.30.0）：快档是用 skip **占位**，不是删条目。台账分键记两档 total，
        # check.py 据 total_full／total_fast 断言相等。这里做判据反证——把一份台账改坏，
        # 直接喂给判据函数，必须报错；不落盘、不碰真台账。
        # v3.36.1（H-21 收口）：判据按源码指纹分三支，守卫的 triple 反证各取一支——
        #   两档指纹都是当前源码却两个数＝真不守恒，必须报错（证明守卫没被放宽掉）；
        #   一档当前一档旧＝正常中间态，必须放行（证明 [3.57]／[3.58] 不再被误伤）；
        #   旧格式缺指纹＝无法锚定，必须放行（装包的人不得被「装完即红」拦住）。
        # 注入台账的「当前源码指纹」运行期现算真值（写死的假指纹会随脚本改动失真——
        # 与铁律教训同一型：注入内容须运行期现算，才不会随升版变假绿/假红）。
        try:
            import tempfile as _tf_fast, hashlib as _hl_fast
            _sig_now = _hl_fast.sha256(
                open(os.path.join(HERE, "smoke-test.py"), "rb").read()).hexdigest()
            _sig_old = _hl_fast.sha256(b"demo-source-older").hexdigest()
            _bad_dir = _tf_fast.mkdtemp(prefix="dcr_led_")
            os.makedirs(os.path.join(_bad_dir, "core"), exist_ok=True)
            _bad_led = os.path.join(_bad_dir, "core", "_smoke-baseline.json")
            open(_bad_led, "w", encoding="utf-8").write(json.dumps(
                {"total": 270, "total_full": 270, "total_fast": 265,
                 "failed": 0, "mode": "full", "sig_full": _sig_now, "sig_fast": _sig_now},
                ensure_ascii=False))
            _errs_before = len(_m.ERRS)
            _old_root = getattr(_m, "ROOT", None)
            _m.ROOT = _bad_dir     # 让判据在临时目录找台账
            _m.check_smoke_count()
            _caught = len(_m.ERRS) > _errs_before
            _m.ERRS[:] = _m.ERRS[:_errs_before]
            # 异指纹（mode 档＝当前源码、另一档＝旧源码）＝正常中间态，必须放行不报错
            open(_bad_led, "w", encoding="utf-8").write(json.dumps(
                {"total": 270, "total_full": 270, "total_fast": 265,
                 "failed": 0, "mode": "fast", "sig_full": _sig_old, "sig_fast": _sig_now},
                ensure_ascii=False))
            _m.check_smoke_count()
            _passed_mid = len(_m.ERRS) == _errs_before
            _m.ERRS[:] = _m.ERRS[:_errs_before]
            # 旧格式（缺指纹）＝无法锚定，也必须放行（装包的人不得被「装完即红」拦住）
            open(_bad_led, "w", encoding="utf-8").write(json.dumps(
                {"total": 270, "total_full": 270, "total_fast": 265, "failed": 0, "mode": "full"},
                ensure_ascii=False))
            _m.check_smoke_count()
            _passed_legacy = len(_m.ERRS) == _errs_before
            _m.ERRS[:] = _m.ERRS[:_errs_before]
            if _old_root is not None:
                _m.ROOT = _old_root
            check("两档守恒判据：同指纹（同一份源码）两档项数不等须报「不守恒」", _caught,
                  "已报不守恒" if _caught else "未拦（假绿）")
            check("两档守恒判据：异指纹（源码改过只跑一档）须放行不报错——H-21 中间态", _passed_mid,
                  "放行" if _passed_mid else "误伤（假红）")
            check("两档守恒判据：旧格式台账（缺指纹）须放行不报错——装包不得「装完即红」", _passed_legacy,
                  "放行" if _passed_legacy else "误伤（假红）")
            # 在线源双向咬合：配置状态与文档表述必须一致。判据是双向的，
            # 故两向各注入一次，再加一支「配了源且文档一致」的对照——
            # 只做两向注入，一个"见谁都咬"的判据同样能过；对照才证明它分得清。
            try:
                import tempfile as _tf_up, json as _js_up, shutil as _sh_up

                def _mk_up(murl, page, doctext):
                    _d = _tf_up.mkdtemp(prefix="dcr_up_")
                    os.makedirs(os.path.join(_d, "scripts"), exist_ok=True)
                    open(os.path.join(_d, "scripts", "config.json"), "w", encoding="utf-8").write(
                        _js_up.dumps({"update": {"manifest_url": murl, "download_page": page,
                                                 "check_online_by_default": False}}, ensure_ascii=False))
                    open(os.path.join(_d, "version.json"), "w", encoding="utf-8").write(
                        _js_up.dumps({"latest": {"download_page": page or ""}}, ensure_ascii=False))
                    for _fn in ("README.md", "SKILL.md", "安装使用教程.md"):
                        open(os.path.join(_d, _fn), "w", encoding="utf-8").write(doctext)
                    return _d

                def _probe_up(murl, page, doctext):
                    _d = _mk_up(murl, page, doctext)
                    _m.HERE = os.path.join(_d, "scripts")
                    _m.ROOT = _d
                    _n0 = len(_m.ERRS)
                    _m.check_update_source()
                    _caught_up = len(_m.ERRS) > _n0
                    del _m.ERRS[_n0:]
                    _sh_up.rmtree(_d, ignore_errors=True)
                    return _caught_up

                _oh, _orr = _m.HERE, _m.ROOT
                try:
                    _u = "https://example.invalid/version.json"
                    _p = "https://example.invalid/releases"
                    _decl_off = "本分发未配在线源，manifest_url 故意留空。"
                    _decl_on = "在线源已配：manifest_url 指向公开的版本清单。"
                    _c_on_off = _probe_up(_u, _p, _decl_off)   # 配了源却说未配 → 须报
                    _c_off_on = _probe_up("", "", _decl_on)    # 没配源却说能查 → 须报
                    _c_ok = _probe_up(_u, _p, _decl_on)        # 一致 → 不得误报
                finally:
                    _m.HERE, _m.ROOT = _oh, _orr
                check("在线源咬合：配置已配源而文档仍称「未配在线源」→ 须报", _c_on_off,
                      "已报" if _c_on_off else "未拦（口径与事实相反却放行）")
                check("在线源咬合：配置未配源而文档不提「未配」→ 须报", _c_off_on,
                      "已报" if _c_off_on else "未拦（读者会以为能查，实际一查即空）")
                check("在线源咬合（对照）：配置已配源且文档一致 → 不得误报", not _c_ok,
                      "放行" if not _c_ok else "误伤（见谁都咬）")
            except Exception as e:
                check("在线源咬合：双向注入＋对照（配源说未配／未配不说／一致）", False, repr(e))
        except Exception as e:
            check("两档守恒判据：指纹三支反证（同指纹报／异指纹放／缺指纹放）", False, repr(e))

        # ── 反向注入（铁律 25.5.3：门禁须证明拦得住，不做注入等于"尚未落实"）──
        # 上面几条是**正向断言**（现状必须合规），只能证明"现在是对的"；
        # 证明不了"将来改坏了会被拦住"。故在临时目录造一个**假技能目录**（拷 scripts/），
        # 故意改坏一处，跑一次 check.py，要求它**必须报错**。用完即删。
        inj = _inject_gate_tests(tempfile.mkdtemp(prefix="dcr-inject-"))
        for name, ok, detail in inj:
            check(name, ok, detail)
    except Exception as e:
        check("版本与依赖自检", False, repr(e))

    # --- 4. 汇总 ---
    print("\n" + "=" * 62)
    print(f"结果：通过 {len(PASSES)} 项，失败 {len(FAILS)} 项，跳过 {len(SKIPS)} 项")
    # 记账：把本次真实项数落盘，供 check.py 校验「文档里写的项数」是否属实。
    # 两档项数守恒（全量把 OCR 两步拆开，快档合并为一步，总数一致），故只记 total。
    # v3.30.0：**同一档位的 total 分键记录**（total_full / total_fast），check.py 据此断言两档相等。
    # 背景：曾有 fast 比 full 少 4 项（用一条 skip 顶掉四条 check），两档不再守恒时
    # check_smoke_count 会拿 fast 的 total 去比文档，导致「在别的机器上装完即红」。
    _tot = len(PASSES) + len(FAILS) + len(SKIPS)
    _mode = "fast" if a.fast else "full"
    try:
        # 先读旧值再开写——顺序不能颠倒：以 "w" 打开那一刻文件已被截断，此时再读只会得到空串，
        # 另一档的项数就会被静默抹成 null（本项初版即踩此坑）。
        _old = {}
        try:
            _old = json.loads(open(SMOKE_LEDGER, encoding="utf-8").read())
        except Exception:
            _old = {}
        # v3.36.1（H-21 收口）：台账给每档各记一份「源码指纹」＝跑该档时 smoke-test.py
        # 自身的 sha256。check_smoke_count 据此区分「两档数值不等」的真伪：
        # 同指纹却两个数＝真不守恒（须报错）；异指纹＝源码改过、另一档待刷新（正常中间态）。
        import hashlib as _hl
        _sig = _hl.sha256(open(os.path.join(HERE, "smoke-test.py"), "rb").read()).hexdigest()
        with open(SMOKE_LEDGER, "w", encoding="utf-8") as f:
            json.dump({"_说明": "冒烟结果台账（smoke-test.py 自动生成，运行侧生成物不随开发侧留存）；"
                               "供 check.py 校验 README/教程所写项数是否为真。"
                               "total_full／total_fast 两键各自记最近一次该档的项数，"
                               "check.py 断言二者相等——两档项数必须守恒，否则文档口径无法同时成立。"
                               "sig_full／sig_fast 记跑该档时 smoke-test.py 的 sha256："
                               "项数不等时同指纹＝真不守恒（报错），异指纹＝源码改过的正常中间态（放行）。",
                       "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                       "mode": _mode,
                       "total": _tot,
                       "total_full": _tot if _mode == "full" else _old.get("total_full"),
                       "total_fast": _tot if _mode == "fast" else _old.get("total_fast"),
                       "sig_full": _sig if _mode == "full" else _old.get("sig_full"),
                       "sig_fast": _sig if _mode == "fast" else _old.get("sig_fast"),
                       "passed": len(PASSES), "failed": len(FAILS), "skipped": len(SKIPS)},
                      f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("提示：冒烟台账写入失败（不影响本次结果）：", repr(e))
    if SKIPS:
        print("跳过项（可选依赖缺失，不计入失败）：")
        for s in SKIPS:
            print("  -", s)
    if FAILS:
        print("失败项：")
        for f in FAILS:
            print("  -", f)
    else:
        print("全部通过：预处理/交付物/内容自检链路可用。")
    print("=" * 62)
    if not a.keep:
        # LibreOffice 转换 PDF 后可能短暂占用文件，直接 rmtree 会被静默忽略而留下残渣；
        # 故改为重试清理，并在确实清不掉时显式提示（不再静默）。
        for _ in range(4):
            shutil.rmtree(work, ignore_errors=True)
            if not os.path.exists(work):
                break
            time.sleep(1.5)
        if os.path.exists(work):
            tip = ("（位于 base/输出，属客户文档集中区，请尽快手动删除）"
                   if a.in_base else "（位于系统临时目录，不影响正式输出区）")
            print("提示：测试产物未能完全清理（可能仍被 LibreOffice 占用），请稍后手动删除：", work, tip)
        else:
            print("已清理测试产物（--keep 可保留）。")

        # 清掉**冒烟自己产生的字节码缓存**（2026-12-04 补）。
        # 为什么必须清：冒烟会 import 技能里的脚本模块（如 legal-parse.py、
        # revision-engine.py），Python 随即在 scripts/__pycache__ 写下 .pyc。
        # 而门禁有一条「缓存防护」检查——发现 __pycache__ 会报 1 个错。
        # 于是**上一轮冒烟污染源目录，下一轮的「完整副本跑 check.py 须 0 错」
        # 就报假红**（实测：连跑两次，第二轮 5 项失败，全是这一类）。
        # 这是冒烟自己的污染自己受罚——不清理就等于让测试互相干扰。
        # 清法与 check.py --clean 同源：只删 __pycache__ 目录，不动别的。
        _pyc = []
        for _r, _ds, _fs2 in os.walk(HERE):
            if os.path.basename(_r) == "__pycache__":
                _pyc.append(_r)
        for _d in _pyc:
            shutil.rmtree(_d, ignore_errors=True)
        if _pyc:
            print("已清理冒烟产生的字节码缓存（%d 处）" % len(_pyc))
        # 字节码临时目录（pycache_prefix）一并清掉
        if _PYC_DIR:
            shutil.rmtree(_PYC_DIR, ignore_errors=True)
    else:
        print("测试产物已保留：", work)
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
