#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E3  门禁自检类：自身不发起任何网络请求，只调度本机子进程（check.py / smoke-test.py）
"""
技能体检 · selfcheck（v3.47.16 新增，第二十七节）
===============================================================================
把「门禁 / 冒烟 / 版本锚点 / 产物一致性」四件事收成**一次运行、一张表**。

为什么要有它（不是锦上添花）：这四件事原先要分别敲四条命令、四份输出各自读一遍，
结论靠人脑拼。人脑拼结论就会出两种错——**漏看**（某段红了没注意）与**顺手乐观**
（「基本正常」）。体检把它机械化为：**每条检查都带数字，结论只有两档**。

设计约束（写死，别改宽）：
  · **只读不写**：不跑 --sign、不动任何文件、不在技能目录留 __pycache__；
  · **没跑就说没跑**：「结果」列不许把未执行的项写成通过；
  · **SKIP 不抵通过**：跳过就是跳过，原因照实写；
  · **结论两档**：`全绿，处于可发布态` ／ `N 项待修`——没有「基本正常」这个档。

用法：
  python scripts/selfcheck.py             # 快档（门禁 ＋ 冒烟快档 ＋ 锚点 ＋ 产物）
  python scripts/selfcheck.py --full      # 含全量冒烟（发布前跑）
  python scripts/selfcheck.py --json      # 机器可读
  python scripts/selfcheck.py --no-smoke  # 只跑门禁与锚点（改完文件先看这一眼，约 20 秒）
"""

import sys as _sys
_sys.dont_write_bytecode = True          # 不在技能目录留 __pycache__
try:
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import argparse
import hashlib
import json
import os
import re
import subprocess
import unicodedata

sys = _sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable or "python3"


# ---------------------------------------------------------------- 工具
def _read(p):
    try:
        with open(p, encoding="utf-8-sig") as f:
            return f.read()
    except Exception:
        return ""


def _width(s):
    """CJK 显示宽度（表格对齐用）——全角算 2，半角算 1。"""
    w = 0
    for ch in s:
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def _pad(s, n):
    return s + " " * max(0, n - _width(s))


def _run(cmd, timeout=3600):
    """跑子进程，返回 (rc, 合并输出)。输出统一按 UTF-8 收，坏字替换不炸。"""
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "（超时 %d 秒）" % timeout
    except FileNotFoundError as e:
        return 127, "（无法执行：%s）" % e


# ---------------------------------------------------------------- 检查项
def check_gate():
    """门禁：check.py。返回 (ok, 结果文案, 原始摘要)。"""
    p = os.path.join(HERE, "check.py")
    if not os.path.exists(p):
        return False, "未跑（缺 check.py）", ""
    rc, out = _run([PY, p, "--quiet"], timeout=900)
    m_err = re.search(r"错误\s*(\d+)\s*项，警告\s*(\d+)\s*项", out)
    m_ok = re.search(r"警告\s*(\d+)\s*项，提示\s*(\d+)\s*项", out)
    if rc == 0 and m_ok:
        return True, "0 错 0 警（提示 %s 项）" % m_ok.group(2), out
    if m_err:
        return False, "%s 错 %s 警 —— 未通过" % (m_err.group(1), m_err.group(2)), out
    return False, "异常退出（rc=%d）" % rc, out


def check_smoke(full=False):
    """冒烟：smoke-test.py --fast / --full。返回 (ok, 结果文案, 明细 dict)。"""
    p = os.path.join(HERE, "smoke-test.py")
    if not os.path.exists(p):
        return False, "未跑（缺 smoke-test.py）", {}
    cmd = [PY, p, "--full" if full else "--fast"]
    rc, out = _run(cmd)
    m = re.search(r"结果：通过\s*(\d+)\s*项，失败\s*(\d+)\s*项，跳过\s*(\d+)\s*项", out)
    if not m:
        return False, "异常退出（rc=%d，未见结果行）" % rc, {}
    ps, fl, sk = (int(x) for x in m.groups())
    fails = re.findall(r"(?m)^\[FAIL\]\s*(.+)$", out)
    ok = (rc == 0 and fl == 0)
    txt = "%d 通过 ／ %d 失败 ／ %d 跳过" % (ps, fl, sk)
    if fl:
        txt += "（%s）" % "；".join(fails[:3])
    return ok, txt, {"passed": ps, "failed": fl, "skipped": sk, "fail_items": fails}


def check_counts():
    """项数守恒：台账 total_full == total_fast。"""
    p = os.path.join(ROOT, "core", "_smoke-baseline.json")
    if not os.path.exists(p):
        return False, "未跑（缺台账）", {}
    try:
        d = json.loads(_read(p))
    except Exception as e:
        return False, "台账读不出（%r）" % (e,), {}
    tf, ts = d.get("total_full"), d.get("total_fast")
    if tf is None or ts is None:
        return False, "台账缺 total_full/total_fast", d
    if tf == ts:
        return True, "快档 %d ＝ 全量 %d" % (ts, tf), d
    # 源码改过（sig 不同）属正常中间态：照实报，但判为待修（须补跑另一档）
    same_sig = d.get("sig_full") and d.get("sig_full") == d.get("sig_fast")
    tail = "（同指纹＝真不守恒）" if same_sig else "（异指纹＝源码改过，另一档待复跑）"
    return False, "快档 %s ≠ 全量 %s%s" % (ts, tf, tail), d


def check_anchors():
    """版本锚点：version.json / SKILL.md / VERSION.md 三处。"""
    vj = _read(os.path.join(ROOT, "version.json"))
    sk = _read(os.path.join(ROOT, "SKILL.md"))
    vm = _read(os.path.join(ROOT, "VERSION.md"))
    v_json = v_skill = v_md = None
    try:
        v_json = json.loads(vj)["latest"]["version"].lstrip("vV")
    except Exception:
        pass
    m = re.search(r"(?m)^version:\s*([\w.\-]+)\s*$", sk)
    if m:
        v_skill = m.group(1)
    m = re.search(r"当前\s*\*\*v?([\w.\-]+)\*\*", vm)
    if m:
        v_md = m.group(1)
    got = {"version.json": v_json, "SKILL.md": v_skill, "VERSION.md": v_md}
    if not all(got.values()):
        miss = [k for k, v in got.items() if not v]
        return False, "解析失败（%s）" % "、".join(miss), got
    if len(set(got.values())) == 1:
        return True, "三处一致 %s" % v_json, got
    return False, "三处不一致 %s" % " ／ ".join("%s %s" % (k, v) for k, v in got.items()), got


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def _check_latest_dir(ld, ddir):
    """交付位（`dist/_最新版/`）核对：实物 ↔ `RELEASE.md` 清单必须一一对应。

    为什么单列这一段（2026-12-02，方案 A）：交付位存在的意义就是"取包只看这一处"，
    一旦目录里的实物与清单对不上（少一件、多一件、被换成旧包），它就从"唯一可信入口"
    退化成"又一个要人自己数的地方"，而且**退化时屏幕上毫无异样**——少一个文件不会报错，
    只会让下一个人再问一遍"千问版呢"。故：缺清单＝红，清单与实物不等＝红，sha 不符＝红。
    """
    names = sorted(f for f in os.listdir(ld) if f.endswith((".zip", ".skill")))
    actual = set(names)
    rel = lambda n: os.path.relpath(os.path.join(ld, n), ddir)     # noqa: E731
    rows = [(n, _sha(os.path.join(ld, n))[:12], rel(n)) for n in names]
    detail = {"dir": ddir, "latest": ld, "files": rows}

    man = os.path.join(ld, "RELEASE.md")
    if not os.path.isfile(man):
        return False, "交付位缺 RELEASE.md 清单（无法核对＝等于没有交付位）", detail
    txt = open(man, encoding="utf-8").read()
    decl = re.findall(r"^\|\s*`([^`]+\.(?:zip|skill))`\s*\|\s*(\d+)\s*\|\s*`([0-9a-f]{12})`\s*\|",
                      txt, re.M)
    if not decl:
        return False, "RELEASE.md 里解析不到文件清单（表格式变了？）", detail

    bad = []
    dmap = {n: (int(sz), sh) for n, sz, sh in decl}
    miss = sorted(actual - set(dmap))
    lack = sorted(set(dmap) - actual)
    if lack:
        bad.append("清单列了 %d 件、实物缺 %s" % (len(dmap), "、".join(lack[:3])))
    if miss:
        bad.append("实物多出清单外文件 %s（清单是唯一交付口径）" % "、".join(miss[:3]))
    for n, sh, _p in rows:
        if n in dmap:
            sz, dsh = dmap[n]
            if dsh != sh:
                bad.append("%s 的 sha256 与清单不符（实物 %s／清单 %s）" % (n, sh, dsh))
            elif sz != os.path.getsize(os.path.join(ld, n)):
                bad.append("%s 的字节数与清单不符" % n)

    qwen = [r for r in rows if "千问" in r[0]]
    main = [r for r in rows if "千问" not in r[0]]
    head = "交付位 %d 件（主包 %d ／ 千问 %d，清单核对%s）" % (
        len(rows), len(main), len(qwen), "未过" if bad else "通过")
    if bad:
        return False, head + "：" + "；".join(bad[:3]), detail
    if not qwen:
        if "千问包未跟出" in txt:
            return None, head + "（千问包未跟出）", detail
        return False, head + "：清单未声明千问包状态（缺件与未跟出必须写清楚）", detail
    return True, head, detail


def check_dist(version=None):
    """产物一致性：主包与千问包同版本同日期、逐件 sha256。

    找不到 dist 时**不判失败**——技能装在用户机器上没有 dist 是常态，
    照实写「未出包」即可（体检只报事实，不替人制造红项）。

    2026-12-02（方案 A）：`dist/_最新版/` 存在时**只认这一处**——它才是"本次该发什么"
    的唯一定义；回头去扫全目录会把 `archive/` 的历史版本与 `_最新版/` 的副本一起数进来，
    得出"主包 4 件／千问 8 件"这种没人看得懂、也没人敢信的读数。
    """
    cands = [os.path.join(ROOT, "dist"),
             os.path.join(os.path.dirname(ROOT), "dist"),
             os.path.join(os.path.dirname(os.path.dirname(ROOT)), "dist")]
    dirs = [d for d in cands if os.path.isdir(d)]
    if not dirs:
        return None, "未发现 dist（本次未出包或已清空）", {}

    # 交付位优先（方案 A）：只要某个 dist 下有 `_最新版/`，就以它为准、且**只认这一处**。
    # 多个 dist 并存时按版本挑——交付位里装的不是当前版本，说明那是别处留下的旧交付位，
    # 直接采信会报出"当前版 0 件"这种与事实相反的话。
    for d in dirs:
        ld = os.path.join(d, "_最新版")
        if not os.path.isdir(ld):
            continue
        names = [f for f in os.listdir(ld) if f.endswith((".zip", ".skill"))]
        if version and not any(version in n for n in names):
            continue
        return _check_latest_dir(ld, d)

    def _collect(d):
        out = []
        skip = os.path.abspath(os.path.join(d, "_最新版"))
        for base, dns, fs in os.walk(d):
            dns[:] = [x for x in dns if os.path.abspath(os.path.join(base, x)) != skip]
            for f in fs:
                if f.endswith((".skill", ".zip")):
                    out.append(os.path.join(base, f))
        return out

    # 多个 dist 目录并存时（开发侧常见：dev/dist 留着旧产物），**只认装着当前版本产物的那个**
    # ——否则会拿别处的旧包当"本次产物"，报出「dist 无 X 的产物」这种自相矛盾的结论。
    ddir, files = None, []
    for d in dirs:
        got = _collect(d)
        if version and any(version in os.path.basename(f) for f in got):
            ddir, files = d, got
            break
    if ddir is None:
        ddir = max(dirs, key=lambda d: len(_collect(d)))
        files = _collect(ddir)
    if not files:
        return None, "dist 为空（本次未出包）", {"dir": ddir}
    # 只认当前版本的产物（旧版本留着属历史，不算不一致）
    if version:
        files = [f for f in files if version in os.path.basename(f)]
        if not files:
            return None, "未发现当前版 %s 的产物（已查 %s）" % (version, "、".join(dirs)), {}
    rows = []
    for f in sorted(files):
        rows.append((os.path.basename(f), _sha(f)[:12], os.path.relpath(f, ddir)))
    qwen = [r for r in rows if "千问" in r[2]]
    main = [r for r in rows if "千问" not in r[2]]
    dates = set(re.findall(r"_(20\d{6})_", " ".join(r[0] for r in rows)))
    detail = {"dir": ddir, "files": rows, "dates": sorted(dates)}
    txt = "主包 %d 件 ／ 千问包 %d 件" % (len(main), len(qwen))
    if dates:
        txt += "，日期 %s" % "、".join(sorted(dates))
    if len(dates) > 1:
        return False, txt + "（日期不一致）", detail
    if main and not qwen:
        return None, txt + "（千问包未跟出）", detail
    return True, txt, detail


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(description="技能体检（门禁／冒烟／锚点／产物，一张表）")
    ap.add_argument("--full", action="store_true", help="含全量冒烟（默认只跑快档）")
    ap.add_argument("--no-smoke", action="store_true", help="只跑门禁与锚点，不跑冒烟")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    a = ap.parse_args()

    # rows 每行：(检查项, 入口, 结果, ok_or_None, 核心?)
    # 「核心」＝不作结论就不成立的项（门禁/冒烟/项数/锚点）。缺了核心项必须
    # 说「未跑，不作可发布结论」，不能因为「没红」就说全绿——那是自欺。
    # 产物一项不列为核心：装在用户机器上没有 dist 是常态，不能因此永远绿不了。
    rows = []
    ok_gate, txt_gate, _ = check_gate()
    rows.append(("门禁", "check.py", txt_gate, ok_gate, True))

    ok_anchor, txt_anchor, anchors = check_anchors()
    ver = anchors.get("version.json") if isinstance(anchors, dict) else None
    rows.append(("版本锚点", "version.json · SKILL.md · VERSION.md", txt_anchor, ok_anchor, True))

    smoke_detail = {}
    if a.no_smoke:
        rows.append(("冒烟（快档）", "smoke-test.py --fast", "未跑（--no-smoke）", None, True))
    else:
        ok_sm, txt_sm, smoke_detail = check_smoke(full=a.full)
        rows.append(("冒烟（%s档）" % ("全量" if a.full else "快"), 
                     "smoke-test.py --%s" % ("full" if a.full else "fast"),
                     txt_sm, ok_sm, True))
        if not a.full:
            rows.append(("冒烟（全量档）", "smoke-test.py --full", "未跑（加 --full 跑）", None, False))

    ok_cnt, txt_cnt, _ = check_counts()
    rows.append(("项数守恒", "core/_smoke-baseline.json", txt_cnt, ok_cnt, True))

    ok_dist, txt_dist, dist_detail = check_dist(ver)
    rows.append(("产物一致性", "dist/", txt_dist, ok_dist, False))

    bad = [r for r in rows if r[3] is False]
    unrun = [r for r in rows if r[3] is None and r[4]]
    if bad:
        verdict = "%d 项待修（见上表）" % len(bad)
    elif unrun:
        verdict = "%d 项未跑（不作可发布结论）" % len(unrun)
    else:
        verdict = "全绿，处于可发布态"

    if a.json:
        print(json.dumps({
            "verdict": verdict, "green": (not bad and not unrun),
            "rows": [{"item": i, "entry": e, "result": r, "core": c,
                      "ok": (None if o is None else bool(o))} for i, e, r, o, c in rows],
            "version": ver, "anchors": anchors,
            "smoke": smoke_detail, "dist": dist_detail,
        }, ensure_ascii=False, indent=2))
        return 0 if (not bad and not unrun) else 1

    # ---- 表（Markdown 三列表：检查项 ｜ 入口 ｜ 结果）----
    hdr = ("检查项", "入口", "结果")
    w1 = max(_width(hdr[0]), *(_width(r[0]) for r in rows)) + 2
    w2 = max(_width(hdr[1]), *(_width(r[1]) for r in rows)) + 2
    print("| " + _pad(hdr[0], w1) + "| " + _pad(hdr[1], w2) + "| " + hdr[2] + " |")
    print("|" + "─" * (w1 + 1) + "|" + "─" * (w2 + 1) + "|" + "─" * 36 + "|")
    for i, e, r, o, _c in rows:
        mark = "" if o is None else ("" if o else "  ⚠")
        print("| " + _pad(i, w1) + "| " + _pad(e, w2) + "| " + r + mark + " |")
    print()
    print("体检结论：%s" % verdict)
    print()
    print("版本锚点：version.json %s ｜ SKILL.md %s ｜ VERSION.md %s%s"
          % (anchors.get("version.json"), anchors.get("SKILL.md"),
             anchors.get("VERSION.md"), "" if ok_anchor else "（不一致，须统一）"))
    if ok_dist:
        # 千问包会同时出中英双名（同指纹），按 sha 去重后再列，免得一句话里堆六个摘要
        def _uniq(kind):
            seen, out = set(), []
            for n, h, rp in dist_detail.get("files", []):
                is_q = "千问" in rp
                if (kind == "q") != is_q or h in seen:
                    continue
                seen.add(h)
                out.append(h)
            return out
        print("产物：%s，同版本同日期；sha256 前 12 位 —— 主包 %s ／ 千问包 %s"
              % (txt_dist, "、".join(_uniq("m")) or "—", "、".join(_uniq("q")) or "—"))
    else:
        print("产物：%s" % txt_dist)
    if bad:
        print()
        print("待修项：")
        for i, e, r, o, _c in bad:
            print("  · %s（%s）：%s" % (i, e, r))
    if unrun:
        print()
        print("未跑项（核心，须补齐后才有结论）：")
        for i, e, r, o, _c in unrun:
            print("  · %s（%s）：%s" % (i, e, r))
    return 0 if (not bad and not unrun) else 1


if __name__ == "__main__":
    sys.exit(main())
