#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""plot_input_count.py - 生成 Rime（小狼毫）输入统计折线图（可切换 按天聚合/按分钟聚合 尺度）。

数据源::

    input_count.txt        日汇总（权威）：start_iso / total_* / day=YYYYMMDD day_words=N day_keys=N
    input_count_raw.txt    分钟级原始：e=YYYYMMDDHHMM w=<字数> k=<按键数>
    keylog\YYYYMMDD.txt    按键明细（每天一个）：每个有按键的分钟一行「行首 HHMM + 依次按下的键」
                           图表页单击数据点显示该点按过的键、双击生成 txt 副本并用默认程序打开
                           （副本自动删掉对应行之前的内容 = 首行即对应行；由 keylog_helper.py 执行）

尺度口径：
  * 卡片汇总与每日明细表 —— 以 input_count.txt 的 day= 行为准（与 ii 弹窗显示的数字完全一致）。
  * 按天聚合/按分钟聚合 —— 由 input_count_raw.txt 聚合（细粒度，但只含开始记录分钟级之后的数据）。
    组距均可在页面上输入：分钟 1–1440、天 1–365。按天聚合组距设为 1 天时完全覆盖原「每日」图表，
    因此「每日」标签已删除。

页面交互要点（细节见 chart_ui/chart.js 里的注释与 README.md「2026-10-24 更新」）：
  * 「隐藏 [m] 及以下的 [上屏字数/按键次数]」的 m 按指标分别记住（每个面板各一份，切换互不覆盖）。
  * 纵轴最大值可点着改：点某档刻度数字 -> 它成为该轴最大值；点最顶上那个 -> 减半；
    字、键各自独立，折线图与直方图都支持；改组距/改阈值/换指标后回到自动算法。
  * 直方图的悬停提示只在柱子上出现（柱间空白不响应）。
  * 按天聚合的数据点单击也能看该天的按键明细（与按分钟聚合同一套提示框与面板）。

用法::

    python plot_input_count.py                     # -> input_count_chart.html
    python plot_input_count.py --png               # 可选 PNG（需 matplotlib，按日尺度）
"""

import argparse
import base64
from pathlib import Path

import chart_settings
import calendar
import datetime
import html
import json
import math
import os
import re
import subprocess
import sys
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SUMMARY = os.path.join(BASE_DIR, "input_count.txt")
DEFAULT_RAW = os.path.join(BASE_DIR, "input_count_raw.txt")
DEFAULT_OUTPUT = os.path.join(BASE_DIR, "input_count_chart.html")
KEYLOG_HELPER = os.path.join(BASE_DIR, "keylog_helper.py")
KEYLOG_HELPER_PORT = 47321

DAY_RE = re.compile(r"^\s*day=(\d{8})\s+day_words=(-?\d+)\s+day_keys=(-?\d+)\s*$")
TOTAL_RE = re.compile(r"^\s*total_words=(-?\d+)\s+total_keys=(-?\d+)\s*$")
START_RE = re.compile(r"^\s*start_iso=(\S.*)$")
RAW_RE = re.compile(r"^\s*e=(\d{12})\s+w=(-?\d+)\s+k=(-?\d+)\s*$")

# 全页主题色唯一来源：上屏字数=蓝、按键次数=橙。
# CSS / 页面 JS / 静态兜底 SVG 里一律写占位符 __CW__ / __CK__，build_html() 末尾统一替换；
# 想换配色只改这两行。
COLOR_WORDS = "#2563eb"
COLOR_KEYS = "#f59e0b"
WEEKDAY_COLORS = [
    "rgba(255,255,0,0.10)",
    "rgba(192,192,192,0)",
    "rgba(255,0,0,0.10)",
    "rgba(138,43,226,0.10)",
    "rgba(30,144,225,0.10)",
    "rgba(46,204,113,0.10)",
    "rgba(0,0,0,0.05)",
]

# 仅限制「无 JS 时静态兜底 SVG」的最长点数；页面实际图表由 JS 绘制，画出全部数据点
MAX_POINTS = {"day": 365, "minute": 300}


def fmt(n):
    try:
        return "{:,}".format(int(n))
    except (TypeError, ValueError):
        return str(n)


def ensure_keylog_helper():
    """启动按键明细小服务 keylog_helper.py（幂等：已在跑就跳过）。

    图表页「单击显示按键 / 双击开副本」通过 http://127.0.0.1 调用它执行。
    查看每日统计.bat 也会启动一次；这里兜底，直接运行本脚本时功能同样可用。
    """
    if not os.path.isfile(KEYLOG_HELPER):
        return
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:%d/ping" % KEYLOG_HELPER_PORT, timeout=0.6
        ) as resp:
            if resp.status == 200:
                return          # 已经在跑
    except Exception:
        pass
    start_helper(KEYLOG_HELPER)


def start_helper(path):
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    exe = pythonw if os.path.isfile(pythonw) else sys.executable
    try:
        subprocess.Popen(
            [exe, path],
            cwd=BASE_DIR,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, ValueError) as exc:
        print("WARN: cannot start helper: %s" % exc)


def nice_max(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 10
    if value <= 0:
        return 10
    exp = int(math.floor(math.log10(value)))
    base = 10 ** exp
    for mult in (1, 2, 5, 10):
        if value <= mult * base:
            return mult * base
    return 10 * base


def parse_summary(path):
    if not os.path.isfile(path):
        return None
    info = {"start_iso": "", "total_words": 0, "total_keys": 0, "days": {}}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                m = DAY_RE.match(line)
                if m:
                    info["days"][m.group(1)] = (int(m.group(2)), int(m.group(3)))
                    continue
                m = TOTAL_RE.match(line)
                if m:
                    info["total_words"] = int(m.group(1))
                    info["total_keys"] = int(m.group(2))
                    continue
                m = START_RE.match(line)
                if m and not info["start_iso"]:
                    info["start_iso"] = m.group(1).strip()
    except OSError as exc:
        print("WARN: cannot read %s: %s" % (path, exc))
        return None
    return info


def raw_dir_of(path):
    """分钟级数据文件夹：input_count_raw.txt -> input_count_raw（不带扩展名的同名文件夹）。"""
    return os.path.splitext(path)[0]


def raw_sources(path):
    """分钟级数据的全部来源（按时间顺序）：

    1. ``input_count_raw\\YYYYMM.txt`` —— 新版：**每月一个文件**（2026-10-24 起），文件名即年月；
    2. ``input_count_raw.txt``        —— 旧版单文件（还没迁移、或还没换用新 lua 时仍有新数据写进去）；
    3. ``input_count_raw.tmp``        —— 当前这一分钟的流水（由 lua 写入，跨分钟后并入月度文件）。

    旧版文件存在时一并读取，所以「先换生成器、后换 lua」或「先换 lua、后迁移」都不会丢数据。
    """
    out = []
    folder = raw_dir_of(path)
    if os.path.isdir(folder):
        try:
            names = sorted(n for n in os.listdir(folder) if n.lower().endswith(".txt"))
        except OSError as exc:
            print("WARN: cannot list %s: %s" % (folder, exc))
            names = []
        out.extend(os.path.join(folder, n) for n in names)
    if os.path.isfile(path):
        out.append(path)
    tmp_path = os.path.splitext(path)[0] + ".tmp"
    if os.path.isfile(tmp_path):
        out.append(tmp_path)
    return out


def parse_raw(path):
    """解析分钟级原始数据（见 raw_sources：按月文件 + 旧单文件 + 当前分钟流水）。
    返回 {minutekey: (w, k)}（同分钟求和）。"""
    minutes = {}
    for src in raw_sources(path):
        try:
            with open(src, "r", encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    m = RAW_RE.match(raw.strip())
                    if not m:
                        continue
                    key = m.group(1)
                    w = int(m.group(2))
                    k = int(m.group(3))
                    if key in minutes:
                        minutes[key] = (minutes[key][0] + w, minutes[key][1] + k)
                    else:
                        minutes[key] = (w, k)
        except OSError as exc:
            print("WARN: cannot read %s: %s" % (src, exc))
    return minutes


def migrate_legacy_raw(path):
    """一次性迁移：把旧版单文件 ``input_count_raw.txt`` 按月拆进 ``input_count_raw\\YYYYMM.txt``。

    只在「旧文件里有 e= 行」且「按月文件夹还不存在」时执行（即升级后第一次运行），
    旧文件改名为 ``input_count_raw.txt.bak`` 留底，绝不删数据。返回是否做了迁移。
    """
    folder = raw_dir_of(path)
    if not os.path.isfile(path) or os.path.isdir(folder):
        return False
    by_month = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                m = RAW_RE.match(line)
                if not m:
                    continue
                by_month.setdefault(m.group(1)[:6], []).append(line)
    except OSError as exc:
        print("WARN: cannot read %s: %s" % (path, exc))
        return False
    if not by_month:
        return False
    try:
        os.makedirs(folder, exist_ok=True)
        for month in sorted(by_month):
            with open(os.path.join(folder, month + ".txt"), "w",
                      encoding="utf-8", newline="\n") as fh:
                fh.write("\n".join(by_month[month]) + "\n")
        os.replace(path, path + ".bak")
    except OSError as exc:
        print("WARN: cannot migrate %s: %s" % (path, exc))
        return False
    print("NOTE: 分钟级数据已按月拆分：%s -> %s（旧文件保留为 %s.bak，共 %d 个月）"
          % (path, folder, path, len(by_month)))
    return True


def aggregate(minutes, width):
    acc = {}
    for key, (w, k) in minutes.items():
        b = key[:width]
        if b in acc:
            acc[b] = (acc[b][0] + w, acc[b][1] + k)
        else:
            acc[b] = (w, k)
    return acc


_STEP = {
    "minute": datetime.timedelta(minutes=1),
    "day": datetime.timedelta(days=1),
}
_FMT = {
    "minute": "%Y%m%d%H%M",
    "day": "%Y%m%d",
}


def continuous(observed, scale, max_points):
    """把有数据的时间桶补成连续时间轴：缺口补 (0,0)。

    只在渲染图表时补零，让横轴照常显示没打字的时段；数据文件不写这些 0 行。
    至多返回 max_points 个点（取最近的一段）。
    """
    if not observed:
        return []
    fmt = _FMT[scale]
    step = _STEP[scale]
    keys = sorted(observed)
    last = datetime.datetime.strptime(keys[-1], fmt)
    first = datetime.datetime.strptime(keys[0], fmt)
    earliest = last - step * (max_points - 1)
    start = first if first > earliest else earliest
    out = []
    cur = start
    while cur <= last:
        k = cur.strftime(fmt)
        w, kk = observed.get(k, (0, 0))
        out.append((k, w, kk))
        cur = cur + step
    return out


# 横轴短标签
def lab_day(key):
    return "%s-%s" % (key[4:6], key[6:8])


def lab_minute(key):
    return "%s:%s" % (key[8:10], key[10:12])


# 悬停用完整时间
def time_day(key):
    return "%s-%s-%s" % (key[0:4], key[4:6], key[6:8])


def time_minute(key):
    return "%s-%s-%s %s:%s" % (key[0:4], key[4:6], key[6:8], key[8:10], key[10:12])


def date_minute(key):
    """按分钟聚合日期标注：只在每天 0:00 的数据点返回日期（标在该点正下方，覆盖此点以右当天的数据）。"""
    if key[8:12] != "0000":
        return ""
    return "%s-%s-%s" % (key[0:4], key[4:6], key[6:8])


def text_width(s, px=11.0):
    """粗略估算 11px 文本宽度（ASCII 约 0.62em、CJK 约 1em），供横轴刻度防重叠使用。"""
    w = 0.0
    for ch in s:
        w += px if ord(ch) > 0x2E80 else px * 0.62
    return w


def label_stride(labels, dx, gap=12.0):
    """横轴刻度步长：保证相邻标签中心距 >= 最大标签宽 + gap，任何组距/点数都不重叠。"""
    if not labels:
        return 1
    max_w = max(text_width(s) for s in labels)
    if dx <= 0:
        return len(labels)
    return max(1, int(math.ceil((max_w + gap) / dx)))


def build_svg(points, label_fn, time_fn, date_fn=None):
    """双纵轴折线图 SVG。points: [(key, w, k)]。含可视点 + 悬停命中区（JS 提示框）。

    date_fn 可选：返回非空字符串的点视为「新的一天 0:00」，在其正下方标注日期
    （该日期覆盖此点以右的数据），并画一条浅色日分隔线。
    横轴时刻刻度按实际文本宽度自动定步长，任何组距都绝不重叠。
    """
    n = len(points)
    width, height = 1000, 430
    ml, mr, mt, mb = 78, 78, 58, 64
    pw = width - ml - mr
    ph = height - mt - mb
    wmax = nice_max(max([p[1] for p in points] or [0]))
    kmax = nice_max(max([p[2] for p in points] or [0]))

    def x_at(i):
        return ml + (pw * 0.5 if n <= 1 else pw * float(i) / (n - 1))

    def y_at(v, vmax):
        return mt + ph * (1.0 - float(v) / vmax)

    out = []
    out.append(
        '<svg class="chart" viewBox="0 0 %d %d" xmlns="http://www.w3.org/2000/svg" '
        'preserveAspectRatio="xMidYMid meet">' % (width, height)
    )

    steps = 5
    for s in range(steps + 1):
        frac = s / float(steps)
        y = mt + ph * (1.0 - frac)
        out.append(
            '<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#e5e7eb" stroke-width="1"/>'
            % (ml, y, ml + pw, y)
        )
        out.append(
            '<text x="%d" y="%.1f" class="yl yl-left" text-anchor="end">%s</text>'
            % (ml - 10, y + 4, fmt(wmax * frac))
        )
        out.append(
            '<text x="%d" y="%.1f" class="yl yl-right" text-anchor="start">%s</text>'
            % (ml + pw + 10, y + 4, fmt(kmax * frac))
        )

    out.append(
        '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#9ca3af" stroke-width="1.2"/>'
        % (ml, mt + ph, ml + pw, mt + ph)
    )

    y_time = mt + ph + 22
    y_date = mt + ph + 42

    # 日分隔线 + 日期标注（每天 0:00 的数据点正下方）
    # 防重叠：相邻日期文字的边界之间至少留 8px，放不下就跳过（组距很大时每个点都是 0:00）。
    if date_fn:
        last_right = None
        for i, (key, w, k) in enumerate(points):
            dlab = date_fn(key)
            if not dlab:
                continue
            x = x_at(i)
            out.append(
                '<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#d1d5db" '
                'stroke-width="1" stroke-dasharray="3 4"/>' % (x, mt, x, mt + ph)
            )
            half = text_width(dlab) / 2.0
            if last_right is None or (x - half) >= last_right + 8:
                out.append(
                    '<text x="%.1f" y="%d" class="xl xd" text-anchor="middle">%s</text>'
                    % (x, y_date, html.escape(dlab))
                )
                last_right = x + half

    # 时刻刻度：按文本宽度定步长，任何组距都不重叠
    labels = [label_fn(p[0]) for p in points]
    dx = (pw / float(n - 1)) if n > 1 else float(pw)
    stride = label_stride(labels, dx)
    for i in range(0, n, stride):
        x = x_at(i)
        out.append(
            '<text x="%.1f" y="%d" class="xl" text-anchor="middle">%s</text>'
            % (x, y_time, html.escape(labels[i]))
        )

    kpts = " ".join("%.1f,%.1f" % (x_at(i), y_at(points[i][2], kmax)) for i in range(n))
    wpts = " ".join("%.1f,%.1f" % (x_at(i), y_at(points[i][1], wmax)) for i in range(n))
    out.append(
        '<polyline points="%s" fill="none" stroke="%s" stroke-width="2" '
        'stroke-linejoin="round"/>' % (kpts, COLOR_KEYS)
    )
    out.append(
        '<polyline points="%s" fill="none" stroke="%s" stroke-width="2.5" '
        'stroke-linejoin="round"/>' % (wpts, COLOR_WORDS)
    )

    # 可视数据点
    for i, (key, w, k) in enumerate(points):
        x = x_at(i)
        out.append(
            '<circle cx="%.1f" cy="%.1f" r="3.2" fill="%s"/>'
            % (x, y_at(k, kmax), COLOR_KEYS)
        )
        out.append(
            '<circle cx="%.1f" cy="%.1f" r="3.2" fill="%s"/>'
            % (x, y_at(w, wmax), COLOR_WORDS)
        )

    # 悬停命中区（透明大圆，带数据，供 JS 提示框显示）
    for i, (key, w, k) in enumerate(points):
        x = x_at(i)
        tip_t = html.escape(time_fn(key), quote=True)
        attrs = 'data-label="%s" data-w="%s" data-k="%s"' % (tip_t, fmt(w), fmt(k))
        out.append(
            '<circle class="hit" cx="%.1f" cy="%.1f" r="14" %s/>'
            % (x, y_at(w, wmax), attrs)
        )
        out.append(
            '<circle class="hit" cx="%.1f" cy="%.1f" r="14" %s/>'
            % (x, y_at(k, kmax), attrs)
        )

    out.append(
        '<line x1="%d" y1="24" x2="%d" y2="24" stroke="%s" stroke-width="3"/>'
        % (ml, ml + 28, COLOR_WORDS)
    )
    out.append('<text x="%d" y="29" class="legend">上屏字数</text>' % (ml + 36))
    out.append(
        '<line x1="%d" y1="24" x2="%d" y2="24" stroke="%s" stroke-width="3"/>'
        % (ml + 190, ml + 218, COLOR_KEYS)
    )
    out.append('<text x="%d" y="29" class="legend">按键数</text>' % (ml + 226))

    out.append(
        '<text x="%d" y="%d" class="axis-title" text-anchor="middle">字</text>'
        % (ml - 44, mt - 12)
    )
    out.append(
        '<text x="%d" y="%d" class="axis-title" text-anchor="middle">键</text>'
        % (ml + pw + 46, mt - 12)
    )

    out.append("</svg>")
    return "\n".join(out)


def build_weekday_map(minutes):
    """日期 -> 星期（0=周日 … 6=周六），供页面「星期底色」使用。

    星期由 Python 标准库 ``calendar``（万年历算法，与系统时区/本地设置无关）算出，
    覆盖数据首尾之间的**每一天**（不只是有记录的日期），这样任何组距下数据桶的
    起始日期都一定能在表里查到。内嵌成 ``window.WEEKDAY={"20260926":5,…}`` 交给前端。
    """
    if not minutes:
        return {}
    keys = sorted(minutes)
    try:
        first = datetime.datetime.strptime(keys[0][:8], "%Y%m%d").date()
        last = datetime.datetime.strptime(keys[-1][:8], "%Y%m%d").date()
    except ValueError:
        return {}
    out = {}
    step = datetime.timedelta(days=1)
    day = first
    while day <= last:
        # calendar.weekday(): 0=周一 … 6=周日；页面的图例顺序是「周日为每星期第一天」，故 +1 取模后
        # 0=周日、1=周一 … 6=周六，正好对应 WD_FILL。
        out[day.strftime("%Y%m%d")] = (calendar.weekday(day.year, day.month, day.day) + 1) % 7
        day += step
    return out


def card(key, value, note=""):
    note_html = " <small>%s</small>" % html.escape(note) if note else ""
    return (
        '<div class="card"><div class="k">%s</div>'
        '<div class="v">%s%s</div></div>'
        % (html.escape(key), value, note_html)
    )


def build_html(data, generated_at, summary_path, raw_path):
    days_map = data["days"]                       # 日汇总（权威，= ii 弹窗数字）
    minutes = data["minutes"]
    raw_days = aggregate(minutes, 8)
    wd_map = build_weekday_map(minutes)            # 日期->星期（calendar 万年历），供「星期底色」

    # 每日以汇总为准（保证与 ii 弹窗一致）；分钟级只在汇总缺失时补位
    day_map = dict(raw_days)
    day_map.update(days_map)

    # 图表：把缺口补 0 成连续时间轴（仅渲染，不写回数据文件），横轴照常显示没打字的时段
    dayagg_points = continuous(raw_days, "day", MAX_POINTS["day"])
    minute_points = continuous(minutes, "minute", MAX_POINTS["minute"])
    # 卡片/汇总仍用「有数据」的观测值，避免被补 0 的空档拉低
    day_obs = [(k, day_map[k][0], day_map[k][1]) for k in sorted(day_map)]

    cards = []
    today = datetime.date.today().strftime("%Y%m%d")
    if today in day_map:
        cards.append(
            card(
                "今天",
                "%s <small>字 / %s 键</small>"
                % (fmt(day_map[today][0]), fmt(day_map[today][1])),
            )
        )
    else:
        cards.append(card("今天", "<small>尚未记录</small>"))
    cards.append(card("记录天数", fmt(len(day_map)), "天"))
    cards.append(card("累计上屏", fmt(data["total_words"]), "字"))
    cards.append(card("累计按键", fmt(data["total_keys"]), "键"))
    # 2026-10-24：按要求删掉「日均上屏」「日均按键」两张卡片（连同它们的计算代码），
    # 其余卡片（今天 / 记录天数 / 累计上屏 / 累计按键 / 分钟级记录）不变。
    cards.append(card("分钟级记录", fmt(len(minutes)), "条"))
    ui = Path(BASE_DIR) / "chart_ui"

    def asset(name):
        return (ui / name).read_text(encoding="utf-8")

    def encode(data):
        return base64.b64encode(data).decode("ascii")

    try:
        if not chart_settings.CONFIG.exists():
            with chart_settings.CONFIG.open("xb") as config:
                config.write(chart_settings.EXAMPLE.read_bytes())
        source, _ = chart_settings.read_config()
        key = chart_settings.token()
    except (OSError, ValueError) as exc:
        print("WARN: settings unavailable:", exc)
        source, key = "", ""

    rows = "".join("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" %
                   (time_day(k), fmt(w), fmt(n)) for k, w, n in reversed(day_obs))
    fields = {
        "CSS": asset("style.css"),
        "FONT": encode((ui / "symbols.woff2").read_bytes()),
        "SCRIPT": asset("chart.js").replace("// SETTINGS_JS", asset("settings.js")),
        "CONFIG": encode(source.encode("utf-8")), "TOKEN": key,
        "CARDS": "".join(cards), "ROWS": rows, "COUNT": str(len(day_obs)),
        "DAY": build_svg(dayagg_points, lab_day, time_day).replace(
            '<svg class="chart"', '<svg id="dagsvg" class="chart"', 1),
        "MINUTE": build_svg(minute_points, lab_minute, time_minute, date_fn=date_minute).replace(
            '<svg class="chart"', '<svg id="minsvg" class="chart"', 1),
        "GENERATED": html.escape(generated_at), "START": html.escape(data["start_iso"] or "—"),
        "SUMMARY": html.escape(summary_path), "RAW": html.escape(raw_dir_of(raw_path)),
        "COLORS": json.dumps(WEEKDAY_COLORS),
        "WEEKDAY": json.dumps(wd_map, separators=(",", ":"), sort_keys=True),
        "MIN_RAW": json.dumps([[k, w, n] for k, (w, n) in sorted(minutes.items())], separators=(",", ":")),
    }
    doc = re.sub(r"@@([A-Z_]+)@@", lambda m: fields[m[1]], asset("template.html"))
    return doc.replace("__CW__", COLOR_WORDS).replace("__CK__", COLOR_KEYS)


def try_png(data, html_path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    day_map = dict(aggregate(data["minutes"], 8))
    day_map.update(data["days"])   # 汇总为准
    keys = sorted(day_map)
    xs = [datetime.datetime.strptime(k, "%Y%m%d") for k in keys]
    ws = [day_map[k][0] for k in keys]
    ks = [day_map[k][1] for k in keys]

    fig, ax1 = plt.subplots(figsize=(12, 4.5))
    ax1.plot(xs, ws, color=COLOR_WORDS, marker="o", lw=2, label="上屏字数")
    ax1.set_ylabel("上屏字数", color=COLOR_WORDS)
    ax1.tick_params(axis="y", labelcolor=COLOR_WORDS)
    ax2 = ax1.twinx()
    ax2.plot(xs, ks, color=COLOR_KEYS, ls="--", marker="s", lw=1.8, label="按键数")
    ax2.set_ylabel("按键数", color="#d97706")
    ax2.tick_params(axis="y", labelcolor="#d97706")
    ax1.set_title("每日输入统计")
    fig.autofmt_xdate(rotation=45)
    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax1.legend(h1 + h2, l1 + l2, loc="upper left")
    fig.tight_layout()
    png_path = os.path.splitext(html_path)[0] + ".png"
    fig.savefig(png_path, dpi=120)
    plt.close(fig)
    return png_path


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Generate a day/by-day/by-minute line chart (HTML) from Rime input data."
    )
    ap.add_argument("--input", default=DEFAULT_SUMMARY, help="path to input_count.txt (daily summary)")
    ap.add_argument("--raw", default=DEFAULT_RAW, help="path to input_count_raw.txt (minute raw)")
    ap.add_argument("--output", default=DEFAULT_OUTPUT, help="path of HTML chart to write")
    ap.add_argument("--png", action="store_true",
                    help="also save PNG if matplotlib is installed (optional, day scale)")
    ap.add_argument("--read-only", action="store_true", help="skip migration of legacy raw data")
    args = ap.parse_args(argv)

    summary = parse_summary(args.input)
    if not args.read_only:
        migrate_legacy_raw(args.raw)      # 旧版单文件 -> 按月文件（只做一次，旧文件留 .bak）
    raw_minutes = parse_raw(args.raw)
    missing = (summary is None) and (not raw_minutes)
    if summary is None:
        summary = {"start_iso": "", "total_words": 0, "total_keys": 0, "days": {}}
        print("NOTE: summary file not found: %s" % args.input)
    if not raw_minutes:
        print("NOTE: raw file not found or empty: %s" % args.raw)

    day_map = dict(aggregate(raw_minutes, 8))
    day_map.update(summary["days"])   # 汇总为准
    total_w = summary["total_words"]
    total_k = summary["total_keys"]
    if total_w == 0 and total_k == 0:
        total_w = sum(v[0] for v in day_map.values())
        total_k = sum(v[1] for v in day_map.values())
    data = {
        "start_iso": summary["start_iso"],
        "total_words": total_w,
        "total_keys": total_k,
        "minutes": raw_minutes,
        "days": summary["days"],
    }
    summary_path, raw_path = args.input, args.raw
    if missing:
        print("NOTE: no data files yet - chart will show empty state")

    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    doc = build_html(data, now, summary_path, raw_path)

    try:
        out_dir = os.path.dirname(os.path.abspath(args.output))
        if out_dir and not os.path.isdir(out_dir):
            os.makedirs(out_dir)
        with open(args.output, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(doc)
    except OSError as exc:
        print("ERROR: cannot write %s: %s" % (args.output, exc))
        return 1

    start_helper(chart_settings.__file__)
    ensure_keylog_helper()   # 图表页「单击看按键 / 双击开副本」需要本地小服务

    size = os.path.getsize(args.output)
    print("OK: %d minute bucket(s) -> %s" % (len(data["minutes"]), args.output))
    print("OK: chart written: %s (%d bytes)" % (args.output, size))
    if size < 500:
        print("WARN: chart file looks too small")
        return 1

    if args.png:
        if not (data["minutes"] or data["days"]):
            print("SKIP: no data, no PNG")
        else:
            try:
                png_path = try_png(data, args.output)
                print("OK: PNG written: %s" % png_path)
            except ImportError:
                print("SKIP: matplotlib not installed, no PNG generated")
            except Exception as exc:
                print("WARN: PNG generation failed: %s" % exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
