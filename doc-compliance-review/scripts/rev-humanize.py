#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  接触文档内容 → 绝对离线，不得引入任何网络库
"""rev-humanize.py —— 修订痕迹拟真引擎（拟真层，不改一个字）

输入一份已含 Word 修订痕迹（w:ins / w:del）的 .docx，输出一份
「时间轴、批注、文档属性互相咬合」的副本，让痕迹读起来像人一条条改的。

要解决的五个具体破绽（都是脚本生成的典型形态，实测于本技能 make-docx 产物）：

  1. 全篇所有修订同一秒。成因：date 在循环外取一次，写进 43 条痕迹。
     表现为修订窗格里 43 行全是同一时间，一眼看出批量生成。
  2. 修订与批注差 8 小时。成因：修订用本地时间却没换算就缀 `Z`（声明 UTC），
     批注由 python-docx 取真 UTC。同一份文件里两套时基，比同秒更致命——
     批注时间会早于它所批的那句话 8 小时。
  3. docProps/core.xml 的 created／modified 停在 2013-12-23T23:15:00Z。
     这是 python-docx 模板固定值，等于在属性面板上写明「脚本产物」。
  4. docProps/app.xml 的 TotalTime=0／Words=0／Characters=0／revision=1。
     等于声明「这份文件从未被正常编辑」。
  5. 修订时刻与条款体量无关。60 字的通知和 600 字的违约条款同样耗时，
     而真人不会。

做法：**段落级时间轴**。先给全篇每个段落算停留时长，累加成一条时间线；
再把每条修订落到「它所在段落的时刻」上。这样没被修改的段落也占了时间——
「看了 40 条、改了 12 条」这件事在时间上成立，而不是只落在 12 个点上。

时长模型（不是均匀随机——均匀随机是另一种机器味）：

    停留 = (6 + 2.2·√字数) × 复杂度 × 抖动
    复杂度 = 1 + 0.12 × min(4, 命中词数)     命中词：金额/期限/责任/管辖/保密…
    抖动   = exp(N(0, 0.33))                  对数正态：多数接近 1，偶有 3 倍长停顿

会话结构（真人连续审阅必然有断点）：

    · 首读缓冲：第一条修订不早于起点 +6~15 分钟（先通读、看目录）
    · 间隙：累计工作 45~60 分钟插入 5~18 分钟（起身、看邮件）
    · 午休：跨 12:00–13:30 跳到 13:30 之后
    · 禁跨天：铺到当日 19:30 之后则整体压缩重排，并在报告里说明

不做的事：

  · 不改正文一个字。写盘前比对「文字序列指纹」，不一致直接拒写（退出码 2）。
  · 不伪造跨天历史。跨天的「审阅时间」最容易被文件系统 mtime、邮件时间、
    对方收到的版本戳穿，一处对不上就成了不实陈述。本引擎只做同日。
  · 不增减修订条数。要「少改几处」是内容决定，不归它管。

用法：

    python rev-humanize.py 修订版.docx                      # 全自动（末条修订落在「刚刚」）
    python rev-humanize.py 修订版.docx --start "2026-11-27 09:20"
    python rev-humanize.py 修订版.docx --span 98 --seed 42   # 定总时长、可复现
    python rev-humanize.py 拟真版.docx --compare 原修订版.docx  # 验正文逐字未变
    python rev-humanize.py 修订版.docx --dry-run             # 只出时间轴报告

退出码：0 成功；1 输入不可用（无修订/文件损坏）；2 一致性校验失败（拒绝硬改）。
"""
import sys as _sys
_sys.dont_write_bytecode = True   # 不在技能目录留下 __pycache__

# 输出编码自钉：本脚本会被 check.py 与 make-docx 作为子进程/模块使用，
# 不钉则中文 Windows（GBK 控制台）下中文提示会写成乱码。
try:
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import argparse
import datetime
import hashlib
import os
import random
import re
import sys
import zipfile

# ---------------------------------------------------------------- 常量

# 复杂度命中词：出现这些词，真人会停下来想、翻前文、核法条。
# 只作时长加权，不参与任何内容判断。
COMPLEX_WORDS = ("赔偿", "责任", "违约金", "定金", "价款", "价格", "付款", "支付",
                 "期限", "交付", "验收", "管辖", "仲裁", "诉讼", "保密", "知识产权",
                 "个人信息", "解除", "终止", "担保", "保证", "质保", "转让", "独家",
                 "不可抗力", "连带")

# 工作时段（同日）：超出即压缩，不跨天
WORK_END = datetime.time(19, 30)
LUNCH = (datetime.time(12, 0), datetime.time(13, 30))

DEFAULT_TZ = 8             # 默认按东八区解释「钟面时间」
FIRST_READ_MIN = (6, 15)   # 首读缓冲（分钟）
BREAK_EVERY = (45, 60)     # 累计工作多少分钟后休息
BREAK_LEN = (5, 18)        # 休息多久

MARK_RE = re.compile(r'<(w:ins|w:del)\b[^>]*?\bw:date="[^"]*"[^>]*?>')
COMMENT_RE = re.compile(r'<w:comment\b[^>]*?w:date="[^"]*"[^>]*?>')
ANCHOR_RE = re.compile(r'<w:commentRangeStart\b[^>]*?w:id="(\d+)"[^>]*?>')
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


# ---------------------------------------------------------------- 工具

def die(msg, code=1):
    sys.stderr.write("[rev-humanize] %s\n" % msg)
    sys.exit(code)


def draw(rng, lo, hi):
    return rng.uniform(lo, hi)


def complexity(text):
    hits = sum(1 for w in COMPLEX_WORDS if w in text)
    return 1.0 + 0.12 * min(4, hits)


def tzv(tz_hours):
    return datetime.timezone(datetime.timedelta(hours=tz_hours))


def to_w3c(dt):
    """W3CDTF · UTC。Word 存的修订时间就是这个形态（带 Z）。

    唯一正确做法：时间轴全程用 aware datetime，最后一次性换算 UTC 再格式化。
    绝不能在本地时间字符串后面硬挂 Z —— 那正是本引擎要修的那个 8 小时错。
    """
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 读

def load_zip(path):
    try:
        z = zipfile.ZipFile(path)
    except Exception as e:                                   # noqa: BLE001
        die("打不开 %s：%s" % (path, e))
    parts, order = {}, []
    for info in z.infolist():
        parts[info.filename] = z.read(info.filename)
        order.append(info.filename)
    z.close()
    return parts, order


def parse_doc(parts):
    """解析 document.xml，返回 (段落列表, 修订清单)。

    段落列表：[{chars, marks, complex}]，按文档序遍历全部 w:p（含表格内）。
    修订清单：[(段序号, 段内序号, 类型)]，顺序与 XML 中出现顺序一致——写回时靠它对齐。
    """
    from lxml import etree
    if "word/document.xml" not in parts:
        die("不是 Word 文档：缺 word/document.xml")
    root = etree.fromstring(parts["word/document.xml"])

    paras, marks = [], []
    for i, p in enumerate(root.iter(W_NS + "p")):
        txt = "".join((node.text or "") for node in p.iter() if node.tag == W_NS + "t")
        inner = 0
        for node in p.iter():
            if node.tag in (W_NS + "ins", W_NS + "del"):
                # 段落标记修订（w:pPr/w:rPr/w:ins）没有 w:date，不算痕迹
                if node.get(W_NS + "date") is None:
                    continue
                marks.append((i, inner, node.tag[len(W_NS):]))
                inner += 1
        paras.append({"chars": len(txt), "marks": inner, "complex": complexity(txt)})
    return paras, marks


def body_fingerprint(parts):
    """正文指纹：w:t 与 w:delText 的文字序列（含已删文字），用于证明一字未改。"""
    from lxml import etree
    root = etree.fromstring(parts["word/document.xml"])
    buf = []
    for node in root.iter():
        if node.tag in (W_NS + "t", W_NS + "delText"):
            buf.append(node.text or "")
    return hashlib.sha256("\x1f".join(buf).encode("utf-8")).hexdigest()[:16]


def body_stats(parts):
    """(总字符数, 汉字数)——填 app.xml 用。Word 对中文的 Words 约等于字符数。"""
    from lxml import etree
    root = etree.fromstring(parts["word/document.xml"])
    txt = "".join((node.text or "") for node in root.iter()
                  if node.tag in (W_NS + "t", W_NS + "delText"))
    return len(txt), len(re.findall(r'[\u4e00-\u9fff]', txt))


# ---------------------------------------------------------------- 时间轴

def plan_timeline(paras, start, span_min, pace, rng):
    """段落级时间轴。返回 (每段时刻, 每段停留秒数, 会话区间, 诊断)。"""
    # ① 每段停留时长（秒）——「读」与「改」是两件事，必须分开算。
    #    只读：扫过，5 + 1.8·√字数，几十秒量级。
    #    要改：读 + 定位 + 删 + 打字 + 回看，所以再叠一笔固定开销（28 秒）
    #    和按痕迹条数计的编辑量（每处 12 秒，封顶 5 处）。
    #    不分这两档就会得出「改了 43 处只花 5 分钟」——那正是机器节奏。
    raw = []
    for p in paras:
        base = 5.0 + 1.8 * (max(p["chars"], 0) ** 0.5)
        if p["marks"]:
            base = base * 1.5 + 28.0 + 12.0 * min(5, p["marks"])
            base = max(base, 6.0 + 8.0 * p["marks"])   # 容得下「一条痕迹至少 8 秒」
        d = base * p["complex"] * pace * rng.lognormvariate(0.0, 0.33)
        raw.append(max(1.2, d))

    # 首读时长随体量走：2.5 分钟打底 + 0.09·√总字数，夹在 3~18 分钟。
    # 固定 6~15 分钟对两页的须知太长——那等于说「通读两页用了一刻钟」。
    body_chars = sum(p["chars"] for p in paras)
    fr_min = 2.5 + 0.09 * (body_chars ** 0.5)
    fr_min = max(3.0, min(18.0, fr_min)) * rng.uniform(0.85, 1.15)
    first_read = fr_min * 60.0

    # ② 时长标定：--span 给定则整体缩放；否则自动，但不得越过当日工作时段末尾
    avail = _avail_seconds(start)
    target = (span_min * 60.0) if span_min else (sum(raw) + first_read)
    compressed = False
    if target > avail * 0.94:
        target, compressed = avail * 0.94, True
    if target < 60:
        target = min(60.0, avail * 0.9)
    # 缩放只作用于段落停留；首读是独立开销，跟着放大就会出现「通读两页用了 40 分钟」
    k = ((target - first_read) / sum(raw)) if sum(raw) > 0 else 1.0
    k = max(0.2, k)
    raw = [d * k for d in raw]

    # ③ 铺开会话
    t = start + datetime.timedelta(seconds=first_read)
    times, sessions = [], []
    sess_begin, worked = start, first_read
    next_break = draw(rng, *BREAK_EVERY) * 60.0

    for d in raw:
        t_before_lunch = t
        t = _skip_lunch(t, rng)
        if t != t_before_lunch:                       # 跨了午休：上一段会话就此收尾
            sessions.append((sess_begin, t_before_lunch))
            sess_begin, worked = t, 0.0
            next_break = draw(rng, *BREAK_EVERY) * 60.0
        if worked >= next_break:
            gap = draw(rng, *BREAK_LEN) * 60.0
            sessions.append((sess_begin, t))
            t = _skip_lunch(t + datetime.timedelta(seconds=gap), rng)
            sess_begin, worked = t, 0.0
            next_break = draw(rng, *BREAK_EVERY) * 60.0
        times.append(t)
        t += datetime.timedelta(seconds=d)
        worked += d

    sessions.append((sess_begin, times[-1] if times else start))
    info = {"first_read_sec": first_read,
            "work_sec": sum(raw) + first_read,
            "compressed": compressed}
    return times, raw, sessions, info


def _avail_seconds(start):
    """从 start 到当日 WORK_END 的可用秒数（扣除午休重叠部分）。"""
    end = datetime.datetime.combine(start.date(), WORK_END, tzinfo=start.tzinfo)
    if end <= start:
        end = start + datetime.timedelta(hours=6)
    sec = (end - start).total_seconds()
    ls = datetime.datetime.combine(start.date(), LUNCH[0], tzinfo=start.tzinfo)
    le = datetime.datetime.combine(start.date(), LUNCH[1], tzinfo=start.tzinfo)
    overlap = (min(end, le) - max(start, ls)).total_seconds()
    if overlap > 0:
        sec -= overlap
    return max(sec, 600.0)


def _skip_lunch(t, rng):
    ls = datetime.datetime.combine(t.date(), LUNCH[0], tzinfo=t.tzinfo)
    le = datetime.datetime.combine(t.date(), LUNCH[1], tzinfo=t.tzinfo)
    if ls <= t < le:
        return le + datetime.timedelta(seconds=draw(rng, 40, 300))
    return t


# ---------------------------------------------------------------- 写回

def stamp_document(xml, times, stays, marks, rng):
    """把每条修订的 w:date 换成时间轴上的时刻。

    段内第 j 条在段落时刻上顺延：同一段的几处修改是连续动作，间隔以秒计；
    不同段之间才是以分钟计。层级搞反（段内几分钟、段间几秒）最容易被看穿。

    偏移按「本段停留时长」的比例分配，而不是固定 +3j 秒——固定加秒时，
    一段里有 5 条痕迹就会顺延 15 秒，越过停留仅 5 秒的下一段，时间轴出现逆序。
    """
    hits = list(MARK_RE.finditer(xml))
    if len(hits) != len(marks):
        die("一致性校验失败：XML 里 %d 条 w:ins/w:del，解析出 %d 条。"
            "拒绝硬改——数量对不上时按顺序盖时间会把痕迹张冠李戴。"
            % (len(hits), len(marks)), 2)

    per_para = {}
    for pidx, _inner, _k in marks:
        per_para[pidx] = per_para.get(pidx, 0) + 1

    # 段内偏移用「累加步长」而不是「比例 × 抖动」：
    # 比例式抖动给每一项各乘一个 ±15% 的随机数，相邻两项会互相翻转
    # （第 12 条算出 59 秒、第 13 条算出 55 秒），时间轴就出现倒流。
    # 累加步长天然保序，而步长本身有快有慢，正好对应「一句改完接着改下一句、
    # 中间忽然停手看一眼」。
    offsets = {}
    for pidx, n in per_para.items():
        stay = stays[min(pidx, len(stays) - 1)] if stays else 30.0
        budget = stay * 0.70                                   # 落在本段停留的 70% 之内
        steps = [rng.uniform(0.6, 1.4) for _ in range(n)]
        scale = budget / sum(steps) if sum(steps) > 0 else 0.0
        acc = 0.0
        lst = []
        for st in steps:
            acc += st * scale
            lst.append(acc)                                    # 严格递增
        offsets[pidx] = lst

    whens = []
    for pidx, inner, _kind in marks:
        base = times[min(pidx, len(times) - 1)]
        off = offsets[pidx][min(inner, len(offsets[pidx]) - 1)]
        whens.append(base + datetime.timedelta(seconds=off))

    # 兜底单调：任何逆序都压平为「前一条 +1 秒」。宁可间隔略小，不能倒流。
    # 这个计数要报出来：反复出现说明段内偏移在越段，该调参数而不是靠兜底掩盖。
    flat = 0
    for i in range(1, len(whens)):
        if whens[i] <= whens[i - 1]:
            whens[i] = whens[i - 1] + datetime.timedelta(seconds=1)
            flat += 1

    out, cursor = [], 0
    for m, when in zip(hits, whens):
        tag = re.sub(r'w:date="[^"]*"', 'w:date="%s"' % to_w3c(when), m.group(0), count=1)
        out.append(xml[cursor:m.start()])
        out.append(tag)
        cursor = m.end()
    out.append(xml[cursor:])
    return "".join(out), whens, flat


def stamp_comments(xml_doc, xml_comments, times, rng):
    """批注时间 = 其锚点所在段落时刻 + 20~90 秒（先改字，后写批注）。

    python-docx 的 add_comment 不接受 date 参数，只能事后改 comments.xml。
    不接管这一处，修订时间拉长后批注会全挤在生成那一秒，比原来更假。
    """
    anchors = [(int(m.group(1)), m.start()) for m in ANCHOR_RE.finditer(xml_doc)]
    if not anchors:
        return xml_comments, 0
    p_offsets = [m.start() for m in re.finditer(r'<w:p[ >]', xml_doc)]
    cmap = {}
    for cid, off in anchors:
        idx = sum(1 for po in p_offsets if po <= off) - 1
        cmap[cid] = times[max(0, min(idx, len(times) - 1))] + datetime.timedelta(
            seconds=rng.uniform(20, 90))

    def repl(m):
        tag = m.group(0)
        cid = re.search(r'w:id="(\d+)"', tag)
        if not cid or int(cid.group(1)) not in cmap:
            return tag
        return re.sub(r'w:date="[^"]*"',
                      'w:date="%s"' % to_w3c(cmap[int(cid.group(1))]), tag, count=1)

    return COMMENT_RE.sub(repl, xml_comments), len(cmap)


def set_core(xml, author, created, modified, n_sessions):
    """core.xml 四项：创建、修改、最后修改人、修订次数。

    2013-12-23 那个值是 python-docx 模板自带的，必须换掉——
    一份 2026 年的修订稿「创建于 2013」，属性面板一眼看穿。
    """
    def one(pat, val):
        # 注意：lambda 返回的字符串不会被当作替换模板二次解释，
        # 写成 r'\g<1>%s\g<2>' 会把整个标签替换成字面量「\g<1>…」——属性直接损坏。
        return re.sub(pat, lambda m: m.group(1) + str(val) + m.group(2), xml, count=1)

    xml = one(r'(<dcterms:created\b[^>]*>)[^<]*(</dcterms:created>)', created)
    xml = one(r'(<dcterms:modified\b[^>]*>)[^<]*(</dcterms:modified>)', modified)
    xml = one(r'(<cp:revision>)[^<]*(</cp:revision>)', n_sessions)
    if re.search(r'<cp:lastModifiedBy\s*/>', xml):
        xml = re.sub(r'<cp:lastModifiedBy\s*/>',
                     '<cp:lastModifiedBy>%s</cp:lastModifiedBy>' % author, xml, count=1)
    elif "<cp:lastModifiedBy>" in xml:
        xml = one(r'(<cp:lastModifiedBy>)[^<]*(</cp:lastModifiedBy>)', author)
    else:
        xml = re.sub(r'(<cp:keywords\s*/>|<cp:keywords>.*?</cp:keywords>)',
                     lambda m: m.group(0) + '<cp:lastModifiedBy>%s</cp:lastModifiedBy>' % author,
                     xml, count=1)
    return xml


def set_app(xml, total_min, words, chars, app=None):
    """app.xml 统计：编辑总分钟、字数、字符数。

    TotalTime=0 与 Words=0 是「从未被编辑」的直白声明，这里按正文实算填上。
    不改 Pages ——页数由排版决定，脚本猜的页数只会错得更明显。
    """
    def one(pat, val):
        return re.sub(pat, lambda m: m.group(1) + str(val) + m.group(2), xml, count=1)
    xml = one(r'(<TotalTime>)[^<]*(</TotalTime>)', total_min)
    xml = one(r'(<Words>)[^<]*(</Words>)', words)
    xml = one(r'(<Characters>)[^<]*(</Characters>)', chars)
    if app:
        xml = one(r'(<Application>)[^<]*(</Application>)', app)
    return xml


# ---------------------------------------------------------------- 主流程

class HumanizeError(Exception):
    """输入不可处理（无修订痕迹／文件损坏）。make-docx 侧捕获后静默跳过。"""


def humanize_file(path, out=None, author=None, start=None, end=None, span=None,
                  pace=1.0, tz=DEFAULT_TZ, seed=None, app=None, write=True):
    """拟真主入口。返回报告 dict；输入无痕迹时抛 HumanizeError。

    start 与 end 二选一：
      start（钟面时间）——从这一刻开始审，读起来是「干了一阵」；
      end  （钟面时间）——末条修订落在这一刻之前若干分钟，读起来是「刚交完」。
      与 make-docx 联动时传 end＝文件名里的产出时刻，否则会出现
      「文件名 20261127-1400，修订记录到 15:41」——文件比它自己的修改还早。
    """
    if not os.path.isfile(path):
        raise HumanizeError("文件不存在：%s" % path)

    rng = random.Random(seed)
    parts, order = load_zip(path)
    paras, marks = parse_doc(parts)
    if not marks:
        raise HumanizeError("文件里没有修订痕迹（w:ins/w:del），无需拟真")

    doc_xml = parts["word/document.xml"].decode("utf-8")
    authors = re.findall(r'w:author="([^"]+)"', doc_xml)
    author = author or (authors[0] if authors else "")

    # --author 指定时，痕迹本身的 w:author 与批注作者一并换掉。
    # 只改 core 属性不改痕迹，会出现「属性里张三、修订气泡里 ASKLAW」的新破绽。
    if author and authors:
        for name in set(authors):
            if name != author:
                doc_xml = doc_xml.replace('w:author="%s"' % name, 'w:author="%s"' % author)
                if "word/comments.xml" in parts:
                    parts["word/comments.xml"] = parts["word/comments.xml"].decode("utf-8").replace(
                        'w:author="%s"' % name, 'w:author="%s"' % author).encode("utf-8")

    zone = tzv(tz)

    def parse_clock(val, label):
        try:
            return datetime.datetime.strptime(val, "%Y-%m-%d %H:%M").replace(tzinfo=zone)
        except ValueError:
            raise HumanizeError("%s 格式须为「YYYY-MM-DD HH:MM」" % label)

    end_dt = parse_clock(end, "--end") if end else None
    if start:
        start_dt = parse_clock(start, "--start")
    elif end_dt:
        # 先按「终点前 3 小时」铺，再整体平移对齐终点（见下）
        start_dt = end_dt - datetime.timedelta(hours=3)
    else:
        start_dt = datetime.datetime.now(zone).replace(microsecond=0, second=0)

    times, stays, sessions, info = plan_timeline(paras, start_dt, span, pace, rng)

    if end_dt and not start:
        # 以终点为锚：末条修订距终点留 6~15 分钟（保存、回看、交付），整体平移
        buffer = rng.uniform(6, 15) * 60.0
        est_last = times[-1] + datetime.timedelta(seconds=stays[-1] * 0.70)
        shift = (end_dt - datetime.timedelta(seconds=buffer)) - est_last
        times = [t + shift for t in times]
        sessions = [(s + shift, e + shift) for s, e in sessions]
        # 平移后若早于当日 07:00，说明跨度太长，压缩重铺一次（不跨天）
        floor = datetime.datetime.combine(times[0].date(), datetime.time(7, 0), tzinfo=zone)
        if times[0] < floor:
            avail = (end_dt - floor).total_seconds() / 60.0 * 0.75
            times, stays, sessions, info = plan_timeline(paras, start_dt, avail, pace, rng)
            est_last = times[-1] + datetime.timedelta(seconds=stays[-1] * 0.70)
            shift = (end_dt - datetime.timedelta(seconds=buffer)) - est_last
            times = [t + shift for t in times]
            sessions = [(s + shift, e + shift) for s, e in sessions]
    elif not start:
        # 自动：整体平移，使末条修订落在「刚刚」——读起来是刚做完的一次审阅
        back = (datetime.datetime.now(zone) - times[-1]).total_seconds()
        if back > 0:
            times = [t + datetime.timedelta(seconds=back) for t in times]
            sessions = [(s + datetime.timedelta(seconds=back),
                         e + datetime.timedelta(seconds=back)) for s, e in sessions]

    fp_in = body_fingerprint(parts)
    total_chars, han = body_stats(parts)

    new_doc, whens, n_flat = stamp_document(doc_xml, times, stays, marks, rng)

    n_comment = 0
    if "word/comments.xml" in parts:
        cm2, n_comment = stamp_comments(
            doc_xml, parts["word/comments.xml"].decode("utf-8"), times, rng)
        parts["word/comments.xml"] = cm2.encode("utf-8")

    span_min = (whens[-1] - whens[0]).total_seconds() / 60.0
    created = whens[0] - datetime.timedelta(minutes=rng.uniform(25, 60))
    floor_c = datetime.datetime.combine(whens[0].date(), datetime.time(7, 30), tzinfo=zone)
    if created < floor_c:
        created = min(floor_c + datetime.timedelta(minutes=rng.uniform(0, 40)),
                      whens[0] - datetime.timedelta(minutes=5))
    modified = whens[-1] + datetime.timedelta(minutes=rng.uniform(4, 12))
    if "docProps/core.xml" in parts:
        parts["docProps/core.xml"] = set_core(
            parts["docProps/core.xml"].decode("utf-8"), author,
            to_w3c(created), to_w3c(modified), max(1, len(sessions))).encode("utf-8")
    if "docProps/app.xml" in parts:
        parts["docProps/app.xml"] = set_app(
            parts["docProps/app.xml"].decode("utf-8"),
            max(1, int(info["work_sec"] / 60.0)), han, total_chars, app).encode("utf-8")

    parts["word/document.xml"] = new_doc.encode("utf-8")

    # 正文不变校验：改完立刻比，不一致就拒写
    fp_out = body_fingerprint(parts)
    if fp_in != fp_out:
        raise HumanizeError("正文指纹不一致（%s → %s），拒绝写盘" % (fp_in, fp_out))

    out = out or re.sub(r"\.docx$", "", path) + "-拟真.docx"
    if write:
        # 只开写句柄：parts 已在内存里，再开读句柄会在 out == path（原地拟真）时截断源文件
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
            for name in order:
                zo.writestr(name, parts.pop(name, b""))

    return {
        "out": out, "marks": len(marks),
        "ins": sum(1 for m in marks if m[2] == "ins"),
        "paras": len(paras), "changed_paras": len({m[0] for m in marks}),
        "t0": whens[0], "t1": whens[-1], "span_min": span_min,
        "sessions": sessions, "first_read": info["first_read_sec"],
        "created": created, "modified": modified, "comments": n_comment,
        "flat": n_flat, "author": author, "fp": fp_out,
        "total_chars": total_chars, "work_min": int(info["work_sec"] / 60.0),
        "compressed": info["compressed"],
    }


def print_report(r, prefix="[rev-humanize]", quiet_head=False):
    if not quiet_head:
        print("%s 输入：%s" % (prefix, os.path.basename(r.get("src", "")) or "(内存)"))
    print("  修订 %d 条（插入 %d / 删除 %d），分布于 %d/%d 段"
          % (r["marks"], r["ins"], r["marks"] - r["ins"], r["changed_paras"], r["paras"]))
    print("  时间轴：%s → %s（%d 分钟，%d 个会话段）"
          % (fmt(r["t0"]), fmt(r["t1"]), int(r["span_min"]), len(r["sessions"])))
    print("  首读：%d 分 %02d 秒（首条修订距起点）"
          % (r["first_read"] // 60, r["first_read"] % 60))
    for i, (s, e) in enumerate(r["sessions"], 1):
        print("    会话 %d：%s – %s" % (i, fmt(s), fmt(e)))
    print("  文档属性：created %s ／ modified %s ／ 作者 %s ／ 修订次数 %d ／ TotalTime %d 分"
          % (fmt(r["created"]), fmt(r["modified"]), r["author"] or "(未设)",
             len(r["sessions"]), r["work_min"]))
    if r["comments"]:
        print("  批注 %d 条已按锚点段落对齐（+20~90 秒）" % r["comments"])
    if r["flat"]:
        print("  注意：%d 处段内偏移越过了本段停留，已压平为相邻秒（diff 碎片过多时会出现）"
              % r["flat"])
    if r["compressed"]:
        print("  注意：总时长按黄昏上限压缩（禁跨天），如需更长请分两日各跑一次真实审阅")


def cmd_compare(path_a, path_b):
    try:
        pa, _ = load_zip(path_a)
        pb, _ = load_zip(path_b)
    except HumanizeError as e:
        die(str(e))
    fa, fb = body_fingerprint(pa), body_fingerprint(pb)
    print("[rev-humanize] A %s  %s" % (os.path.basename(path_a), fa))
    print("[rev-humanize] B %s  %s" % (os.path.basename(path_b), fb))
    if fa == fb:
        print("  正文逐字相同（含已删文字）——拟真层未改动任何内容")
        return 0
    print("  正文不同：两份文件不是「只改了时间」的关系")
    return 1


def main():
    ap = argparse.ArgumentParser(
        description="修订痕迹拟真引擎：把同一秒的批量痕迹改成有节奏的时间轴（同日，不改正文）")
    ap.add_argument("docx", help="输入 .docx（须已含 w:ins/w:del 修订痕迹）")
    ap.add_argument("-o", "--out", default=None, help="输出路径（默认 <原名>-拟真.docx）")
    ap.add_argument("--author", default=None, help="修订人名字（默认沿用文件中已有的 w:author）")
    ap.add_argument("--start", default=None,
                    help="起算钟面时间「YYYY-MM-DD HH:MM」（默认＝当前时刻回推，读起来是刚审完）")
    ap.add_argument("--end", default=None,
                    help="终点钟面时间：末条修订落在它之前 6~15 分钟（与文件名产出时刻对齐用）")
    ap.add_argument("--span", type=float, default=None, help="总时长（分钟）；不给则按体量自动")
    ap.add_argument("--pace", type=float, default=1.0,
                    help="审阅节奏系数：0.6 快／1.0 标准／1.6 细（默认 1.0）")
    ap.add_argument("--tz", type=int, default=DEFAULT_TZ,
                    help="钟面时间按哪个时区解释（默认 %d，即东八区）" % DEFAULT_TZ)
    ap.add_argument("--seed", type=int, default=None, help="随机种子（同种子可复现同一条时间轴）")
    ap.add_argument("--app", default=None, help="改写 app.xml 的 Application（如需跨平台一致）")
    ap.add_argument("--compare", default=None, help="只比对两份文件的正文指纹，不写文件")
    ap.add_argument("--dry-run", action="store_true", help="只打印时间轴报告，不写文件")
    a = ap.parse_args()

    if a.compare:
        return cmd_compare(a.docx, a.compare)

    try:
        r = humanize_file(a.docx, out=a.out, author=a.author, start=a.start, end=a.end,
                          span=a.span, pace=a.pace, tz=a.tz, seed=a.seed, app=a.app,
                          write=not a.dry_run)
    except HumanizeError as e:
        die(str(e))
    r["src"] = a.docx
    print_report(r)
    if a.dry_run:
        print("  （--dry-run：时间轴已算好但未写盘）")
        return 0
    print("  输出：%s" % r["out"])
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
