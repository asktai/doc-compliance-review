#!/usr/bin/env python3
# net-tier: E0  离线：只读本机日期与本机状态文件，不发起任何网络请求
"""法规库更新提醒（30 天一次 · **只提醒，不自动更新**）

回答一个问题：**该看看法规库是不是该换了？** 只回答「该」或「不该」，
**绝不自己动手换**——换库要联网抓源、要交叉验证、要人工裁决，
那是另一条链路的事（见 `freshness-patrol.py` 与建库工具）。

为什么要有它（2026-12-04 立）
------------------------------------------------------------------------------
法规库是**会过期的资产**：库里的条文是抓源当日的样子，法条会修订、会废止。
v3.22.2 那次《反不正当竞争法》已修订而库里还是 2019 版，隔了 4 个月才发现，
**靠的是人工撞上**——因为没有任何机制在到期时吱一声。

本脚本补的就是那一声。它**只做三件事**：
  ① 记一个「首启日」作为 30 天的起算基准；
  ② 到期时提醒一次，并把「每天最多提醒 3 次」这个上限守住；
  ③ 把使用者的三个选择（马上更新／暂停稍后／知道了不更新）如实记下来。

它**不做**的事（这几条是本脚本存在的全部意义）：
  · **不自动更新**——到期只提醒，绝不自己去抓源、绝不自己去改库；
  · **不联网**——判定只需要「今天是哪天」和「上次到什么时候」，
    全部在本机完成。真正联网换库是使用者点了「马上更新」之后才发生的**另一件事**；
  · **不打扰**——没到期、今天已提醒满 3 次、用户已选过「不更新」，一律静默。

状态存在哪
------------------------------------------------------------------------------
`<工作根目录>/.legal-update-state.json`——**本机状态**，不进 git、不随发布包。
选这个位置而不是技能目录：状态是「这台机器上用过多久」的记录，
跟着技能目录走就变成「谁装过谁的状态」了；跟着工作目录走，
换机器自然重来一遍（重来一遍是对的：新机器上确实还没提醒过）。

三个选择怎么落成状态机
------------------------------------------------------------------------------
    选项 1「好的，马上更新」 → 当天不再提醒（计数置满），
                              换库完成跑 `--mark-updated`，到期日推为「今天 + 30 天」。
    选项 2「暂停，稍后更新」 → **当天不再提醒，次日恢复**（推迟到今天为止）。
    选项 3「知道了，但不更新」 → **本轮周期内不再提醒，下轮恢复**（到期日顺延 30 天）。

到期日的推进只有一条规则：**每次被「跳过」或「已更新」，都推 30 天**。
所以节奏是：首启日 + 30 天第一次提醒，此后每被跳过一次再推 30 天，
被更新过也推 30 天（库里是新的，30 天内没必要再问）。

用法
------------------------------------------------------------------------------
    python scripts/update-notice.py                 # 判定是否该提醒（打开技能时跑这个）
    python scripts/update-notice.py --status        # 只看状态，不产生提醒
    python scripts/update-notice.py --choose 1      # 记录选择：1 马上更新 / 2 暂停 / 3 不更新
    python scripts/update-notice.py --mark-updated   # 库刚更新完，把到期日推为今天 + 30 天
    python scripts/update-notice.py --force         # 强制提醒一次（演示用，不改到期日）
    python scripts/update-notice.py --state-path P  # 指定状态文件（测试与多份隔离用）
    python scripts/update-notice.py --reset         # 清掉本机状态（换机／重装／想重来）
    python scripts/update-notice.py --self-test     # 离线自检（不碰真实状态文件）

判定结果写在 stdout 的 `REMIND=1` / `REMIND=0` 一行，**退出码恒为 0**——
提醒与否不是错误，用退出码区分会让上层编排把它当失败处理。
"""
import sys as _sys
_sys.dont_write_bytecode = True   # 不在技能目录留下 __pycache__

# 输出编码自钉：本脚本可能被 check.py 等**作为子进程 spawn**，父侧按 UTF-8 解码 stdout。
# 不钉的话，中文 Windows（GBK 控制台）下会按 GBK 写出 → 父侧 UTF-8 解出 U+FFFD 乱码 →
# 判据一条都匹配不上，父侧误报「脚本崩了」（v3.26.2 在千问办公实测到的假红）。
try:
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import argparse
import datetime
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _config as _cfgmod     # noqa: E402  工作目录解析走既有机制，不另造一套路径规则

CYCLE_DAYS = 30          # 更新周期：30 天
MAX_DAILY_NOTICES = 3    # 每天最多提醒 3 次
STATE_BASENAME = ".legal-update-state.json"

CHOICES = {
    "1": "好的，马上更新",
    "2": "暂停，稍后更新",
    "3": "知道了，但不更新",
}

# 状态字段说明（写进状态文件，坏了也认得出来）
STATE_FIELDS = (
    "install_date",     # 首启日：30 天的起算基准（首次运行时写下，此后不变）
    "due_date",         # 下次到期日：到这一天且未处理则提醒
    "last_updated",     # 上次真正更新法规库的日期（跑 --mark-updated 时写）
    "notice_date",      # 最近一次提醒的日期（跨天即视为新的一天，计数归零）
    "notice_count",     # 今日已提醒次数（上限 MAX_DAILY_NOTICES）
    "last_choice",      # 使用者上次的选择（"1"/"2"/"3"）
    "snooze_until",     # 暂停到哪一天（含当天；选 2 时写当天）
)


# ---------------------------------------------------------------- 状态文件读写
def state_path(explicit=None):
    """状态文件绝对路径。

    优先用显式参数（测试与多份隔离用）；否则放在工作根目录下——
    **工作根目录由既有机制 `_config.resolve_base` 解析**，本脚本不另写盘符探测逻辑。
    """
    if explicit:
        return os.path.abspath(explicit)
    try:
        cfg = _cfgmod.load()
        # **resolve_base 返回的是 (路径, 来源标签) 元组**，不是路径本身——
        # 直接拿它 os.path.join 会炸（TypeError: expected str, bytes or os.PathLike object, not tuple）。
        # 这个分支原先没被测过（冒烟一律传 --state-path），实测首跑才暴露。
        base = _cfgmod.resolve_base(cfg, create=True)[0]
    except Exception:
        base = os.path.join(os.path.expanduser("~"), _cfgmod.WORKDIR_NAME)
    return os.path.join(base, STATE_BASENAME)


def _blank_state(today):
    """一份全新的状态。首启日＝今天，到期日＝今天 + 30 天。"""
    return {
        "_说明": "法规库更新提醒的本机状态（本机专属：不进 git、不随发布包）",
        "install_date": today.isoformat(),
        "due_date": (today + datetime.timedelta(days=CYCLE_DAYS)).isoformat(),
        "last_updated": None,
        "notice_date": today.isoformat(),
        "notice_count": 0,
        "last_choice": None,
        "snooze_until": None,
        "history": [],
    }


def load_state(path, today):
    """读状态；文件不存在或损坏都**不崩**，损坏时重建并如实告知。

    状态文件坏了不该让整个技能打不开——它是便利记录，不是业务数据。
    """
    fresh = _blank_state(today)
    if not os.path.exists(path):
        return fresh, "新建"
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return fresh, "重建（原文件不是对象）"
    except Exception as e:                                    # noqa: BLE001
        return fresh, "重建（解析失败：%s）" % e
    for k, v in fresh.items():
        if k not in data:
            data[k] = v
    return data, "读取"


def save_state(path, st):
    """写状态。写不进去不崩——退回内存状态，功能降级为「不记状态」而已。"""
    try:
        d = os.path.dirname(path)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception as e:                                    # noqa: BLE001
        print("[update-notice] 状态写入失败（本次提醒仍照常，不影响判定）：%s" % e)
        return False


# ---------------------------------------------------------------- 判定（纯函数）
def _d(s, default=None):
    """把 ISO 日期串转成 date；坏值返回 default。"""
    if not s:
        return default
    try:
        return datetime.date.fromisoformat(str(s)[:10])
    except Exception:                                          # noqa: BLE001
        return default


def evaluate(st, today):
    """判定今天该不该提醒。**纯函数**——不读文件、不写文件，好测。

    返回 dict：
      remind   True/False
      reason   中文理由（给人和给日志看）
      due      到期日
      passed   距到期日的天数（未到期为负）
      count    今日已提醒次数
      cap      每日上限
    """
    install = _d(st.get("install_date"), today)
    due = _d(st.get("due_date"), today + datetime.timedelta(days=CYCLE_DAYS))
    snooze = _d(st.get("snooze_until"))
    notice_date = _d(st.get("notice_date"))
    count = st.get("notice_count")
    count = count if isinstance(count, int) and count >= 0 else 0
    # 跨天即计数归零——「每天 3 次」按自然日算，不按会话算
    if notice_date != today:
        count = 0

    out = {
        "remind": False, "reason": "", "due": due, "passed": (today - due).days,
        "count": count, "cap": MAX_DAILY_NOTICES, "install": install, "snooze": snooze,
    }

    if today < due:
        out["reason"] = "未到期（还有 %d 天）" % (due - today).days
        return out
    if snooze is not None and today <= snooze:
        out["reason"] = "已暂停（暂停至 %s）" % snooze.isoformat()
        return out
    if count >= MAX_DAILY_NOTICES:
        out["reason"] = "今日已提醒 %d 次，达每日上限 %d 次" % (count, MAX_DAILY_NOTICES)
        return out
    out["remind"] = True
    out["reason"] = "已到期 %d 天，应提醒更新" % (today - due).days
    return out


def mark_reminded(st, today):
    """记一次提醒（计数 +1，写今日日期）。返回写好的状态。

    **跨天必须先归零再 +1**：昨天提醒满 3 次（notice_count=3），
    今天第一次提醒若直接 +1 会写成 4 次——**上限是「每天 3 次」，
    不是「累计 3 次」**。evaluate() 里做了跨天归零，但它是纯函数不改状态，
    这里若不归零，跨天那一轮的计数就错了。
    """
    prev_date = _d(st.get("notice_date"))
    prev_count = st.get("notice_count")
    prev_count = prev_count if isinstance(prev_count, int) and prev_count >= 0 else 0
    count = 0 if prev_date != today else prev_count
    st["notice_date"] = today.isoformat()
    st["notice_count"] = count + 1
    return st


def apply_choice(st, choice, today):
    """把使用者的选择落到状态上。**这一步只改「要不要再提醒」，不碰库。**"""
    st["last_choice"] = choice
    st.setdefault("history", []).append(
        {"date": today.isoformat(), "choice": choice, "label": CHOICES.get(choice, "")})
    # 三个选项都意味着「今天别再问我了」——区别只在恢复的时点：
    if choice == "2":
        # 暂停，稍后更新：当天不再提醒，次日恢复
        st["snooze_until"] = today.isoformat()
        st["notice_date"] = today.isoformat()
        st["notice_count"] = MAX_DAILY_NOTICES
    elif choice == "3":
        # 知道了，但不更新：本轮周期内不再提醒，下轮恢复（到期日顺延一个周期）
        st["snooze_until"] = None
        due = _d(st.get("due_date"), today + datetime.timedelta(days=CYCLE_DAYS))
        st["due_date"] = (due + datetime.timedelta(days=CYCLE_DAYS)).isoformat()
        st["notice_date"] = today.isoformat()
        st["notice_count"] = MAX_DAILY_NOTICES
    else:
        # 1「好的，马上更新」：当天不再问；换库完成后跑 --mark-updated 把到期日推后
        st["snooze_until"] = None
        st["notice_date"] = today.isoformat()
        st["notice_count"] = MAX_DAILY_NOTICES
    return st


def mark_updated(st, today):
    """库刚更新完：到期日推为「今天 + 30 天」，并记下更新日。"""
    st["last_updated"] = today.isoformat()
    st["due_date"] = (today + datetime.timedelta(days=CYCLE_DAYS)).isoformat()
    st["snooze_until"] = None
    st["notice_date"] = today.isoformat()
    st["notice_count"] = 0
    return st


# ---------------------------------------------------------------- 输出
def print_notice(st, ev, today, forced=False):
    """输出提醒卡。**文案在这里也留一份**，是为了让「只拿到脚本输出」的场合
    （例如别的技能调用本脚本）也能照样把三个选项摆给使用者。"""
    print("[update-notice] ═══ 法规库更新提醒 ═══")
    print("[update-notice] 首启日（30 天起算基准）：%s" % ev["install"].isoformat())
    if ev["passed"] >= 0:
        print("[update-notice] 到期日：%s（已过 %d 天）" % (ev["due"].isoformat(), ev["passed"]))
    else:
        print("[update-notice] 到期日：%s（还有 %d 天）" % (ev["due"].isoformat(), -ev["passed"]))
    print("[update-notice] 今日已提醒：%d/%d 次" % (ev["count"], ev["cap"]))
    if forced:
        print("[update-notice] （本次为 --force 强制提醒，不改到期日）")
    print("[update-notice] 提醒口径：法规库条文是抓源当日的样子，法条会修订、会废止。")
    print("[update-notice] 本提醒**不会自动更新**——换不换由你定。")
    print("[update-notice] 请选择：")
    print("[update-notice]   1. %s" % CHOICES["1"])
    print("[update-notice]   2. %s" % CHOICES["2"])
    print("[update-notice]   3. %s" % CHOICES["3"])
    print("[update-notice] 选完请把编号告诉 AI（回 1／2／3 即可）。")


def print_status(st, ev, today, path):
    print("[update-notice] 状态文件：%s" % path)
    print("[update-notice] 首启日：%s　到期日：%s" % (ev["install"].isoformat(), ev["due"].isoformat()))
    print("[update-notice] 今日提醒：%d/%d 次　上次选择：%s"
          % (ev["count"], ev["cap"], (CHOICES.get(st.get("last_choice")) or "无")))
    print("[update-notice] 本次判定：%s" % ("该提醒" if ev["remind"] else "不提醒（%s）" % ev["reason"]))


# ---------------------------------------------------------------- 自检
def _self_test():
    """离线自检：把状态机跑一遍，用例全在内存里，不碰真实状态文件。"""
    fails = []
    asserts = []

    def eq(name, got, want):
        asserts.append(name)
        if got != want:
            fails.append("%s：实得 %r，期望 %r" % (name, got, want))

    D = datetime.date
    t0 = D(2026, 12, 4)

    # ① 首启：写下首启日，到期日 = 首启 + 30；此时不提醒
    st = _blank_state(t0)
    eq("首启到期日", st["due_date"], "2027-01-03")
    eq("首启不提醒", evaluate(st, t0)["remind"], False)

    # ② 未到期不提醒
    st2 = _blank_state(t0)
    eq("第 29 天不提醒", evaluate(st2, D(2027, 1, 2))["remind"], False)

    # ③ 第 30 天到期即提醒
    eq("第 30 天提醒", evaluate(st2, D(2027, 1, 3))["remind"], True)

    # ④ 每天最多 3 次：第 4 次不提醒
    st3 = _blank_state(t0)
    for _ in range(3):
        st3 = mark_reminded(st3, D(2027, 1, 3))
    ev = evaluate(st3, D(2027, 1, 3))
    eq("今日第 4 次不提醒", ev["remind"], False)
    eq("上限理由", "上限" in ev["reason"], True)

    # ⑤ 跨天计数归零：次日恢复提醒
    eq("次日恢复提醒", evaluate(st3, D(2027, 1, 4))["remind"], True)

    # ⑤b 跨天记录提醒：昨天满 3 次，今天第一次应记成 **1 次**（不是 4 次）
    st3b = mark_reminded(st3, D(2027, 1, 4))
    eq("跨天计数归零后记 1 次", st3b["notice_count"], 1)
    st3c = mark_reminded(st3b, D(2027, 1, 4))
    eq("同日第二次记 2 次", st3c["notice_count"], 2)

    # ⑥ 选项 2「暂停，稍后更新」：当天不再提醒，次日恢复
    st4 = apply_choice(_blank_state(t0), "2", D(2027, 1, 3))
    eq("选 2 当天不再提醒", evaluate(st4, D(2027, 1, 3))["remind"], False)
    eq("选 2 次日恢复", evaluate(st4, D(2027, 1, 4))["remind"], True)

    # ⑦ 选项 3「知道了，但不更新」：本轮不再提醒，到期日顺延 30 天，下轮恢复
    st5 = apply_choice(_blank_state(t0), "3", D(2027, 1, 3))
    eq("选 3 到期日顺延", st5["due_date"], "2027-02-02")
    eq("选 3 本轮不再提醒", evaluate(st5, D(2027, 1, 3))["remind"], False)
    eq("选 3 本轮内不再提醒", evaluate(st5, D(2027, 2, 1))["remind"], False)
    eq("选 3 下轮恢复", evaluate(st5, D(2027, 2, 2))["remind"], True)

    # ⑧ 选项 1「好的，马上更新」：当天不再问；--mark-updated 后到期日 = 今天 + 30
    st6 = apply_choice(_blank_state(t0), "1", D(2027, 1, 3))
    eq("选 1 当天不再问", evaluate(st6, D(2027, 1, 3))["remind"], False)
    st7 = mark_updated(st6, D(2027, 1, 3))
    eq("更新后到期日", st7["due_date"], "2027-02-02")
    eq("更新后不再提醒", evaluate(st7, D(2027, 1, 3))["remind"], False)
    eq("更新后 30 天内不提醒", evaluate(st7, D(2027, 2, 1))["remind"], False)
    eq("更新后 30 天后恢复", evaluate(st7, D(2027, 2, 2))["remind"], True)

    # ⑨ 状态文件损坏不崩：重建后仍可用
    tmpd = tempfile.mkdtemp(prefix="un_state_")
    try:
        p = os.path.join(tmpd, STATE_BASENAME)
        with open(p, "w", encoding="utf-8") as f:
            f.write("{ 这不是 JSON")
        stx, how = load_state(p, t0)
        eq("坏状态重建", how.startswith("重建"), True)
        eq("坏状态首启日补齐", stx["install_date"], "2026-12-04")
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)

    # ⑩ 写状态文件往返一致
    tmpd2 = tempfile.mkdtemp(prefix="un_state2_")
    try:
        p2 = os.path.join(tmpd2, STATE_BASENAME)
        save_state(p2, _blank_state(t0))
        sty, _ = load_state(p2, t0)
        eq("状态往返一致", sty["due_date"], "2027-01-03")
    finally:
        shutil.rmtree(tmpd2, ignore_errors=True)

    if fails:
        print("[update-notice] 自检失败 %d/%d 项：" % (len(fails), len(asserts)))
        for f in fails:
            print("  [FAIL] %s" % f)
        return 1
    print("[update-notice] 自检通过：%d 组断言全过（首启/到期/每日上限/跨天归零/三选项/坏状态/往返一致）"
          % len(asserts))
    return 0


# ---------------------------------------------------------------- 主流程
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="法规库更新提醒（30 天一次 · 只提醒不自动更新）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state-path", help="状态文件路径（默认在工作根目录下）")
    ap.add_argument("--status", action="store_true", help="只看状态，不产生提醒")
    ap.add_argument("--choose", choices=sorted(CHOICES), help="记录选择：1 马上更新／2 暂停／3 不更新")
    ap.add_argument("--mark-updated", action="store_true", help="库刚更新完，到期日推为今天 + 30 天")
    ap.add_argument("--force", action="store_true", help="强制提醒一次（不改到期日）")
    ap.add_argument("--reset", action="store_true", help="清掉本机状态")
    ap.add_argument("--self-test", action="store_true", help="离线自检（不碰真实状态文件）")
    a = ap.parse_args(argv)

    if a.self_test:
        return _self_test()

    today = datetime.date.today()
    path = state_path(a.state_path)

    if a.reset:
        try:
            if os.path.exists(path):
                os.remove(path)
            print("[update-notice] 已清空本机状态：%s" % path)
        except Exception as e:                                # noqa: BLE001
            print("[update-notice] 清空失败：%s" % e)
            return 0
        return 0

    st, how = load_state(path, today)
    if how != "读取":
        print("[update-notice] 状态：%s（%s）" % (how, path))
        save_state(path, st)

    if a.mark_updated:
        st = mark_updated(st, today)
        save_state(path, st)
        print("[update-notice] 已记：法规库于 %s 更新，下次到期日 %s"
              % (today.isoformat(), st["due_date"]))
        return 0

    if a.choose:
        st = apply_choice(st, a.choose, today)
        save_state(path, st)
        ev = evaluate(st, today)
        print("[update-notice] 已记录选择：%d. %s" % (int(a.choose), CHOICES[a.choose]))
        print("[update-notice] 下次到期日：%s　今日提醒 %d/%d 次"
              % (ev["due"].isoformat(), ev["count"], ev["cap"]))
        if a.choose == "1":
            print("[update-notice] 提醒：换库完成后请跑 --mark-updated，把到期日推后 30 天。")
        return 0

    ev = evaluate(st, today)

    if a.force:
        st = mark_reminded(st, today)
        save_state(path, st)
        ev = evaluate(st, today)     # 重算：让卡上的「今日已提醒」显示记完之后的真实次数
        print_notice(st, ev, today, forced=True)
        print("[update-notice] REMIND=1")
        return 0

    if a.status:
        print_status(st, ev, today, path)
        print("[update-notice] REMIND=%d" % (1 if ev["remind"] else 0))
        return 0

    if ev["remind"]:
        st = mark_reminded(st, today)
        save_state(path, st)
        print_notice(st, ev, today)
        print("[update-notice] REMIND=1")
        return 0

    # 不该提醒：静默（只给一行状态，别拿提醒刷屏）
    print("[update-notice] 不提醒（%s）　下次到期日 %s" % (ev["reason"], ev["due"].isoformat()))
    print("[update-notice] REMIND=0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
