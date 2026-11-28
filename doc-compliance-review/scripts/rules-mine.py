#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  接触私有规则内容 → 绝对离线，零网络库、零出网路径
"""rules-mine.py —— 私有库「口径归纳建议入库」的执行闸门（不归纳，只守门）

**归纳是 AI 的活，写库是脚本的活，两者用一个令牌隔开。**

AI 在审查对话里认出使用者反复表达的口径（预付比例上限／验收留尾款／
管辖必须我方所在地……），提炼成结构化候选后，先跑本脚本的 `preview`：

    python scripts/rules-mine.py preview --cand 候选.json

`preview` 只做三件事：把候选规整成私有库字段、与现有 private/rules.md 去重、
打印一张带**会话码**和**确认码**的入库建议卡。它**绝不写 private/**——
只把候选全文锁进一个令牌文件（隔离目录 ~/.dcr-mined/），供 commit 取用。

使用者照卡回复「入库 <会话码> <确认码>」（如「入库 K7M2QX AC」），
AI 把这句话**原样**交给 `commit`：

    python scripts/rules-mine.py commit --token <令牌路径> --confirm "入库 K7M2QX AC"

**未确认不写，写死在脚本里**（任一条不满足即退 3、绝不碰 private/）：

  1. 无令牌 / 令牌损坏 / 令牌过期          → 拒
  2. confirm 未含令牌里的会话码            → 拒（没看到卡就编不出会话码）
  3. confirm 未含所选确认码 / 无同意词      → 拒（防止 AI 代填）
  4. --pick 为空或不在令牌候选内           → 拒（空选＝不入库）
  5. 令牌生成后 private/rules.md 被改过    → 拒（防 TOCTOU，须重新 preview）
  6. 候选带「已存在」标记却未显式 --allow-dup → 跳过（重复不入库）

候选一旦锁进令牌，commit **只认令牌里的内容**，不接受任何新传的话术——
确认阶段想偷改条款正文做不到。写入前自动备份 private/，并留一条审计记录
（时间／确认原话／选中确认码／写入的 PR-ID／库前后指纹）到隔离目录。

用法：
    python scripts/rules-mine.py preview --cand <候选.json> [--out <令牌目录>]
    python scripts/rules-mine.py commit  --token <令牌.json> --confirm "<用户原话>" [--pick AC] [--allow-dup]

候选 JSON 契约（数组，每项）：
    [{"type":"预付上限","trigger":"小额合同预付款","severity":"★★",
      "position":"预付款不超过合同总价 30%","wording":"本合同预付款为…",
      "source":"审查中用户原话：预付别超三成"}]

E0 档：只读写本机文件，零网络库、零出网路径。
"""
import sys
sys.dont_write_bytecode = True

# stdout 编码自钉：本脚本会被 check.py 作为子进程 spawn，父侧按 UTF-8 解码 stdout，
# 不钉则中文 Windows（GBK 控制台）下父侧解出乱码、误判"判据被删"。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import os
import re
import json
import hashlib
import difflib
import argparse
import datetime
import secrets

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PRIV = os.path.join(ROOT, "private")
RULES = os.path.join(PRIV, "rules.md")
META = os.path.join(PRIV, "meta.md")

# 隔离目录：令牌、备份、审计都不落进 private/（避免被当规则加载或随包分发）
MINED_DIR = os.environ.get("DCR_MINED_DIR") or os.path.join(
    os.path.expanduser("~"), ".dcr-mined")
TOKEN_DIR = os.path.join(MINED_DIR, "tokens")
BAK_DIR = os.path.join(MINED_DIR, "backups")
AUDIT = os.path.join(MINED_DIR, "audit.jsonl")

CODES = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")   # 与尺度题/自定义库一致的字母确认码
MAX_CAND = len(CODES)
TOKEN_TTL_HOURS = 24
DUP_THRESHOLD = 0.72          # difflib 相似度≥此值判为与既有规则重复

TYPES = ("预付上限", "审批会签", "指定管辖", "指定模板", "禁用条款", "其他")
SEVERITIES = ("★", "★★", "★★★")
AGREE_WORDS = ("入库", "采纳", "写入", "确认", "同意", "可以", "要", "好")

RULES_HEADER = (
    "# 私有库 · 企业内控规则\n\n"
    "> 本文件是使用者自己的内控口径，优先级高于行业库与通用库（`<ID>@private` 覆盖）。\n"
    "> 由 `rules-mine.py` 经使用者逐条确认后写入；手动新增／修改见技能「维护私有库」向导。\n"
    "> 触发条件写得越具体，同类合同命中越准；评级 ★／★★／★★★ 对应低／中／高。\n\n"
    "## 内控规则\n\n"
    "| ID | 触发条件 | 评级 | 我方标准立场 | 标准话术 | 来源 |\n"
    "|---|---|---|---|---|---|\n"
)

META_HEADER = (
    "---\n"
    "owner: 使用者私有（企业名可手动补）\n"
    "scope: 企业内控口径\n"
    "inherits: core\n"
    "created: %s\n"
    "last_revised: %s\n"
    "---\n"
)


def _read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def _write(p, s):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)


def _sha_text(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _lib_fingerprint():
    """现有对内控库生效内容的指纹；空库用固定哨兵值。"""
    if not os.path.exists(RULES):
        return "EMPTY"
    return _sha_text(_read(RULES))


def _parse_existing():
    """读现有 rules.md 的生效规则行 → [{id,trigger,...}]。"""
    out = []
    if not os.path.exists(RULES):
        return out
    for line in _read(RULES).splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        m = re.match(r"^PR-(\d+)$", cells[0])
        if not m:
            continue
        out.append({"id": int(m.group(1)), "trigger": cells[1]})
    return out


def _next_id(existing):
    return max([r["id"] for r in existing], default=0) + 1


def _cell(s):
    """表格单元格安全化：竖线转义、换行压平，防止破坏表格结构。"""
    return str(s).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").strip()


def _load_candidates(path):
    """从文件或 stdin 读候选 JSON，逐条校验必填字段。"""
    if path and path != "-":
        raw = _read(path)
    else:
        raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception as e:
        print("[rules-mine] 候选 JSON 解析失败：%s" % e)
        return None
    if isinstance(data, dict):
        data = data.get("candidates")
    if not isinstance(data, list) or not data:
        print("[rules-mine] 候选必须是非空数组")
        return None
    if len(data) > MAX_CAND:
        print("[rules-mine] 候选 %d 条，超过单次上限 %d 条，请分批" % (len(data), MAX_CAND))
        return None
    clean = []
    for i, c in enumerate(data):
        if not isinstance(c, dict):
            print("[rules-mine] 第 %d 条不是对象" % (i + 1))
            return None
        c = dict(c)
        typ = str(c.get("type", "")).strip()
        sev = str(c.get("severity", "★★")).strip()
        trigger = str(c.get("trigger", "")).strip()
        position = str(c.get("position", "")).strip()
        wording = str(c.get("wording", "")).strip()
        if typ not in TYPES:
            print("[rules-mine] 第 %d 条 type=%r 非法（可取：%s）"
                  % (i + 1, typ, "/".join(TYPES)))
            return None
        if sev not in SEVERITIES:
            print("[rules-mine] 第 %d 条 severity=%r 非法（可取 ★/★★/★★★）" % (i + 1, sev))
            return None
        if not trigger or not position:
            print("[rules-mine] 第 %d 条 trigger/position 不得为空" % (i + 1))
            return None
        c.update({"type": typ, "severity": sev, "trigger": trigger,
                  "position": position, "wording": wording,
                  "source": str(c.get("source", "")).strip()})
        clean.append(c)
    return clean


def _dup_of(cand, existing):
    """返回 (是否重复, 最相似规则ID, 相似度)；无既有规则则不重复。"""
    best, bid = 0.0, None
    t = cand["trigger"]
    for r in existing:
        score = difflib.SequenceMatcher(None, t, r["trigger"]).ratio()
        if score > best:
            best, bid = score, r["id"]
    return (best >= DUP_THRESHOLD), bid, round(best, 3)


def cmd_preview(args):
    cands = _load_candidates(args.cand)
    if cands is None:
        return 2
    existing = _parse_existing()
    fp = _lib_fingerprint()
    session = secrets.token_hex(3).upper()      # 6 位会话码，只出现在卡片与令牌里
    nonce = secrets.token_hex(8)
    now = datetime.datetime.now().isoformat(timespec="seconds")

    locked = []
    for i, c in enumerate(cands):
        dup, did, score = _dup_of(c, existing)
        locked.append({
            "code": CODES[i], "type": c["type"], "trigger": c["trigger"],
            "severity": c["severity"], "position": c["position"],
            "wording": c["wording"], "source": c["source"],
            "dup": dup, "dup_of": ("PR-%02d" % did) if dup and did else None,
            "dup_score": score,
        })

    token = {
        "_kind": "rules-mine-token-v1", "nonce": nonce, "session": session,
        "created": now, "ttl_hours": TOKEN_TTL_HOURS, "lib_sha": fp,
        "skill_version": _version(), "candidates": locked,
    }
    os.makedirs(TOKEN_DIR, exist_ok=True)
    tok_path = os.path.join(TOKEN_DIR, "token-%s.json" % nonce)
    _write(tok_path, json.dumps(token, ensure_ascii=False, indent=2))

    # 打印人读建议卡——只列候选，不写库；明确「不确认就不写」
    print("=" * 62)
    print("【口径归纳 · 入库建议卡】会话码 %s（确认时须原样带上）" % session)
    print("=" * 62)
    print("下面是这次从你的表达里归纳出的内控口径。核对无误再确认；")
    print("**不回复、或回复里不带会话码，一律不写入私有库。**\n")
    for c in locked:
        tag = "  ⚠ 与 PR-%02d 重复(%.2f)，默认跳过" % (
            int(c["dup_of"][3:]), c["dup_score"]) if c["dup"] else ""
        print("%s [%s · %s] %s%s" % (c["code"], c["type"], c["severity"], c["trigger"], tag))
        print("    立场：%s" % c["position"])
        if c["wording"]:
            print("    话术：%s" % c["wording"])
        if c["source"]:
            print("    依据：%s" % c["source"])
    dup_n = sum(1 for c in locked if c["dup"])
    print("\n共 %d 条候选%s。要入库哪几条，回：入库 %s <确认码>" % (
        len(locked), "（其中 %d 条与既有重复，默认跳过）" % dup_n if dup_n else "", session))
    print("  例：入库 %s AC   ＝ 只入库 A、C 两条" % session)
    print("  全部入库：入库 %s 全" % session)
    print("-" * 62)
    print("令牌：%s" % tok_path)
    print("（令牌只锁候选内容；写入时只认令牌，不接受临时改的话术）")
    return 0


def _version():
    try:
        d = json.loads(_read(os.path.join(ROOT, "version.json")))
        return d.get("latest", {}).get("version", "")
    except Exception:
        return ""


def _parse_pick(raw, codes):
    """把 'AC' / 'A,C' / 'A C' / '全' 解析成确认码列表（大写、去重、保持候选顺序）。"""
    if not raw:
        return []
    s = str(raw).strip().upper()
    if s in ("全", "ALL", "全部"):
        return list(codes)
    picked = set(re.findall(r"[A-Z]", s))
    return [c for c in codes if c in picked]


def cmd_commit(args):
    # (1)(2) 令牌存在、结构合法
    if not args.token or not os.path.exists(args.token):
        print("[rules-mine] 拒绝：无令牌——必须先跑 preview 生成建议卡与令牌")
        return 3
    try:
        tok = json.loads(_read(args.token))
    except Exception as e:
        print("[rules-mine] 拒绝：令牌损坏（%s）" % e)
        return 3
    if tok.get("_kind") != "rules-mine-token-v1":
        print("[rules-mine] 拒绝：令牌类型不符")
        return 3

    # (1b) 令牌过期（版本变了或超过 TTL 都视为过期）
    try:
        created = datetime.datetime.fromisoformat(tok["created"])
        age_h = (datetime.datetime.now() - created).total_seconds() / 3600.0
    except Exception:
        print("[rules-mine] 拒绝：令牌时间字段损坏")
        return 3
    if age_h < -0.02 or age_h > float(tok.get("ttl_hours", TOKEN_TTL_HOURS)):
        print("[rules-mine] 拒绝：令牌已过期（%.1f 小时）——请重新 preview" % age_h)
        return 3
    if tok.get("skill_version") and tok["skill_version"] != _version():
        print("[rules-mine] 拒绝：技能版本已变（令牌 %s ≠ 当前 %s）——请重新 preview"
              % (tok["skill_version"], _version()))
        return 3

    # (2)(3) 确认原话须含会话码＋同意词＋确认码
    confirm = str(args.confirm or "").strip()
    session = str(tok.get("session", ""))
    if not session or session not in confirm.upper():
        print("[rules-mine] 拒绝：确认原话未含会话码 %s——视为未看到建议卡，不写入" % session)
        return 3
    if not any(w in confirm for w in AGREE_WORDS):
        print("[rules-mine] 拒绝：确认原话无同意词（入库/采纳/写入/确认…）——不写入")
        return 3

    codes = [c["code"] for c in tok.get("candidates", [])]
    picked = _parse_pick(args.pick or "", codes)
    if not picked:
        print("[rules-mine] 拒绝：未选任何确认码（--pick 为空）——空选＝不入库")
        return 3
    bad = [c for c in picked if c not in codes]
    if bad:
        print("[rules-mine] 拒绝：确认码不在令牌内：%s" % ",".join(bad))
        return 3
    # confirm 里须出现所选确认码（防止 AI 代填一个用户没选的组合）。
    # 先把会话码整段从 confirm 里剥掉再核对——会话码是 6 位十六进制，可能含 A–F，
    # 若不剥离，「确认码不符」的用例会被会话码里的字母误判为通过（红绿交替的根源）。
    _rest = confirm.upper().replace(session.upper(), " ")
    _rest_letters = set(re.findall(r"[A-Z]", _rest))
    if not all(c in _rest_letters for c in picked):
        print("[rules-mine] 拒绝：确认原话未含所选确认码 %s" % ",".join(picked))
        return 3

    # (5) TOCTOU：令牌生成后库被改过 → 重新 preview
    if _lib_fingerprint() != tok.get("lib_sha"):
        print("[rules-mine] 拒绝：private/rules.md 在预览后已变更——防串扰，请重新 preview")
        return 3

    chosen = [c for c in tok["candidates"] if c["code"] in picked]
    dud = [c for c in chosen if c["dup"]]
    if dud and not args.allow_dup:
        print("[rules-mine] 提示：跳过与既有重复的 %s（要覆盖须显式 --allow-dup）"
              % ",".join(c["code"] for c in dud))
        chosen = [c for c in chosen if not c["dup"]]
    if not chosen:
        print("[rules-mine] 无条目可写（所选全部重复或未选），未改动私有库")
        return 0

    # 写前备份 private/（隔离目录，不落 private/）
    os.makedirs(BAK_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    for src in (RULES, META):
        if os.path.exists(src):
            dst = os.path.join(BAK_DIR, "%s-%s-%s.bak" % (
                os.path.basename(src), stamp, tok["nonce"][:6]))
            _write(dst, _read(src))

    before = _lib_fingerprint()
    existing = _parse_existing()
    nid = _next_id(existing)
    if not os.path.exists(RULES):
        body = RULES_HEADER
    else:
        body = _read(RULES)
        if not body.endswith("\n"):
            body += "\n"
    written = []
    for c in chosen:
        rid = "PR-%02d" % nid
        nid += 1
        row = "| %s | %s | %s | %s | %s | %s |\n" % (
            rid, _cell(c["trigger"]), c["severity"], _cell(c["position"]),
            _cell(c["wording"] or "（待补话术）"), _cell(c["source"] or "归纳入库"))
        body += row
        written.append({"id": rid, "code": c["code"], "type": c["type"]})
    _write(RULES, body)

    if not os.path.exists(META):
        today = datetime.date.today().isoformat()
        _write(META, META_HEADER % (today, today))

    after = _lib_fingerprint()
    # 审计留痕：确认原话一字不改写进去，便于事后追溯「谁确认了哪几条」
    audit = {
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
        "session": session, "nonce": tok["nonce"],
        "confirm_verbatim": confirm, "picked": picked, "written": written,
        "before_sha": before, "after_sha": after,
        "skill_version": _version(),
    }
    os.makedirs(os.path.dirname(AUDIT), exist_ok=True)
    with open(AUDIT, "a", encoding="utf-8") as f:
        f.write(json.dumps(audit, ensure_ascii=False) + "\n")

    print("[rules-mine] 已写入 %d 条到 private/rules.md：%s" % (
        len(written), "、".join("%s(%s)" % (w["id"], w["code"]) for w in written)))
    print("[rules-mine] 库指纹 %s → %s；备份与审计留痕在 %s" % (
        before[:12], after[:12], MINED_DIR))
    print("[rules-mine] 下次同类合同勾选私有库即自动命中。")
    return 0


def main():
    ap = argparse.ArgumentParser(description="私有库口径归纳入库闸门")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pv = sub.add_parser("preview", help="规整候选＋去重＋出建议卡与令牌（不写库）")
    pv.add_argument("--cand", required=True, help="候选 JSON 文件，'-' 表示 stdin")
    pv.add_argument("--out", default=None, help="令牌目录（默认隔离目录，一般不用改）")

    cm = sub.add_parser("commit", help="凭令牌＋用户确认原话写入（未确认不写）")
    cm.add_argument("--token", required=True, help="preview 生成的令牌 JSON 路径")
    cm.add_argument("--confirm", required=True, help="使用者确认原话（须含会话码＋确认码）")
    cm.add_argument("--pick", default=None, help="要入库的确认码，如 AC 或 全")
    cm.add_argument("--allow-dup", action="store_true", help="允许覆盖与既有重复的规则（默认跳过）")

    args = ap.parse_args()
    if args.cmd == "preview":
        return cmd_preview(args)
    if args.cmd == "commit":
        return cmd_commit(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
