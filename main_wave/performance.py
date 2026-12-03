# -*- coding: utf-8 -*-
"""绩效台账：信号日志 → 日K回填 → 胜率/回撤统计。

设计要点：
  1. 信号日志不可变：每次扫描命中的 A/B/C 各记一条，含入场价、止损线、
     大盘环境、参数版本快照（params_id），后续刷新股池不会覆盖。
  2. 回填按日K真实数据：计算入场后 3/5/10 日收益、区间最大回撤/最大涨幅、
     是否触发止损；未成熟样本（持有日数 < 窗口）不参与胜率统计。
  3. 分组统计：按模式/环境/评分档/参数版本，支持定位"哪组参数该调"。
  4. 组合净值：所有成熟信号按日等权平均，画净值曲线并算最大回撤。

口径说明：
  - 胜率 = 窗口期收益 > 0 的样本占比；另给严格胜率（>2%）。
  - 单笔最大回撤 = 入场后 10 日内最低价相对入场价的跌幅。
  - 组合回撤为等权日收益累计净值的峰谷差，不等同真实账户（未计仓位/成本）。
"""
import hashlib
import json
import os
import time
from collections import defaultdict

import numpy as np

from . import datasource
from . import strategy as st

LOG_PATH = os.path.expanduser("~/.main_wave/signals_log.json")
WINDOWS = (3, 5, 10)
HOLD_MAX = 10


# ---------------------------------------------------------------- 日志读写
def _load():
    if not os.path.exists(LOG_PATH):
        return []
    try:
        with open(LOG_PATH, encoding="utf-8") as f:
            rows = json.load(f)
        return rows if isinstance(rows, list) else []
    except Exception:
        return []


def _save(rows):
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    tmp = LOG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    os.replace(tmp, LOG_PATH)


def params_id(cfg, vol_mult=None):
    """参数版本指纹：调参后 id 变化，用于对比新旧参数组的胜率。"""
    try:
        d = {k: str(v) for k, v in vars(cfg).items() if not k.startswith("_")}
    except Exception:
        d = {}
    d["vol_mult"] = vol_mult
    raw = json.dumps(d, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:8]


def record_signals(result, log=print):
    """扫描完成后落盘三模式信号。返回新增条数。"""
    cfg = result.get("_cfg")
    meta = result.get("meta", {})
    regime = meta.get("regime", "unknown")
    vol_mult = meta.get("vol_mult_used")
    pid = params_id(cfg, vol_mult) if cfg else "none"
    date = time.strftime("%Y-%m-%d")

    rows = _load()
    known = {(r.get("code"), r.get("pattern"), r.get("entry_date")) for r in rows}
    added = 0

    def _add(code, name, pattern, score, price, stop, **extra):
        nonlocal added
        key = (code, pattern, date)
        if key in known:
            return
        item = dict(code=code, name=name, pattern=pattern,
                    entry_date=date, entry_price=round(float(price), 3),
                    score=round(float(score), 1),
                    stop_line=round(float(stop), 3),
                    regime=regime, vol_mult=vol_mult, params_id=pid,
                    recorded_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                    filled=False)
        item.update(extra)
        rows.append(item)
        known.add(key)
        added += 1

    for code, name, a in result.get("stocks", []):
        try:
            score = st.score_of(a, cfg, st.MODE_MAIN_WAVE) if cfg else 0.0
        except Exception:
            score = 0.0
        _add(code, name, "A", score, a.get("close", 0),
             a.get("ma20", 0) * 0.95)

    for key, pat in (("stocks_b", "B"), ("stocks_c", "C")):
        for code, name, info in result.get(key, []):
            _add(code, name, pat, info.get("score", 0),
                 info.get("close", 0), info.get("stop_line", 0))

    if added:
        _save(rows)
    log(f"[绩效台账] 本次记录 {added} 条，累计 {len(rows)} 条 "
        f"(params_id={pid}, regime={regime})")
    return added


def import_from_pool(log=print):
    """从现有观察池初始化日志（用于已有持仓的补充记录）。"""
    path = os.path.expanduser("~/.main_wave/pools.json")
    if not os.path.exists(path):
        log("[绩效台账] 观察池不存在，跳过初始化")
        return 0
    try:
        with open(path, encoding="utf-8") as f:
            pool = json.load(f)
    except Exception:
        return 0
    rows = _load()
    known = {(r.get("code"), r.get("pattern"), r.get("entry_date")) for r in rows}
    scores = {c.get("code"): c.get("score", 0)
              for c in pool.get("candidates", [])}
    added = 0
    for w in pool.get("watch", []):
        key = (w.get("code"), w.get("pattern"), w.get("entry_date"))
        if key in known:
            continue
        rows.append(dict(code=w.get("code"), name=w.get("name", ""),
                         pattern=w.get("pattern", "A"),
                         entry_date=w.get("entry_date", ""),
                         entry_price=round(float(w.get("entry_price", 0)), 3),
                         score=round(float(scores.get(w.get("code"), 0) or 0), 1),
                         stop_line=round(float(w.get("stop_line", 0)), 3),
                         regime="unknown", vol_mult=None, params_id="legacy",
                         recorded_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                         filled=False, source="pool"))
        known.add(key)
        added += 1
    if added:
        _save(rows)
    log(f"[绩效台账] 从观察池导入 {added} 条（累计 {len(rows)}）")
    return added


# ---------------------------------------------------------------- 回填
def _compute(sig, recs):
    dates = [r[0] for r in recs]
    ed = str(sig.get("entry_date", "")).replace("-", "")
    idxs = [i for i, d in enumerate(dates) if d <= ed]
    if not idxs:
        return None
    i = idxs[-1]
    entry = float(sig.get("entry_price", 0))
    if entry <= 0:
        return None

    out = {}
    daily, rdates = [], []
    window_vals = {}
    for k in range(1, HOLD_MAX + 1):
        j = i + k
        if j >= len(recs):
            break
        d = recs[j][0]
        prev_close = recs[j - 1][4]
        dr = (recs[j][4] / prev_close - 1) * 100 if prev_close > 0 else 0.0
        daily.append(round(float(dr), 3))
        rdates.append(d)
        window_vals[k] = round((recs[j][4] / entry - 1) * 100, 2)
    if not daily:
        return None
    for k in WINDOWS:
        out[f"ret_{k}d"] = window_vals.get(k)

    seg = recs[i + 1:i + 1 + HOLD_MAX]
    lows = [r[3] for r in seg]
    highs = [r[2] for r in seg]
    out["max_dd"] = round((min(lows) / entry - 1) * 100, 2) if lows else None
    out["max_up"] = round((max(highs) / entry - 1) * 100, 2) if highs else None
    stop = float(sig.get("stop_line", 0))
    out["hit_stop"] = bool(lows and stop > 0 and min(lows) <= stop)
    out["daily"] = daily
    out["ret_dates"] = rdates
    out["hold_days"] = len(daily)
    out["filled_at"] = time.strftime("%Y-%m-%d")
    return out


def _mark(sig, recs):
    """未成熟信号：记录最新收盘浮盈，便于每日观察（不参与胜率统计）。"""
    dates = [r[0] for r in recs]
    ed = str(sig.get("entry_date", "")).replace("-", "")
    idxs = [i for i, d in enumerate(dates) if d <= ed]
    if not idxs:
        return None
    i = idxs[-1]
    entry = float(sig.get("entry_price", 0))
    if entry <= 0:
        return None
    last = float(recs[i][4])
    return dict(last_close=round(last, 3),
                float_pnl=round((last / entry - 1) * 100, 2),
                bars_since=len(recs) - 1 - i,
                marked_at=time.strftime("%Y-%m-%d"))


def backfill(log=print, limit=None):
    """用日K回填未结算信号。返回成功条数。"""
    rows = _load()
    todo = [r for r in rows if not r.get("filled")]
    if limit:
        todo = todo[:limit]
    if not todo:
        log("[绩效台账] 无待回填信号")
        return 0

    cache = {}
    n = 0
    failed = 0
    for idx, sig in enumerate(todo, 1):
        code = sig.get("code", "")
        if code not in cache:
            try:
                got = datasource.get_kline("hs", code)
                cache[code] = got[1] if got else None
            except Exception:
                cache[code] = None
        recs = cache[code]
        if not recs:
            failed += 1
            continue
        out = _compute(sig, recs)
        if out:
            sig.update(out)
            sig["filled"] = True
            n += 1
        else:
            m = _mark(sig, recs)
            if m:
                sig.update(m)
        if idx % 20 == 0:
            log(f"  回填进度 {idx}/{len(todo)}")
    _save(rows)
    log(f"[绩效台账] 回填完成 {n}/{len(todo)}（接口失败 {failed}）")
    return n


# ---------------------------------------------------------------- 统计
def _score_bucket(r):
    s = float(r.get("score", 0) or 0)
    if s >= 80:
        return "score≥80"
    if s >= 70:
        return "70-79"
    if s >= 60:
        return "60-69"
    return "score<60"


GROUP_FNS = {
    "pattern": lambda r: r.get("pattern", "?"),
    "regime": lambda r: r.get("regime", "?"),
    "score": _score_bucket,
    "params": lambda r: r.get("params_id", "?"),
    "all": lambda r: "全部",
}


def summarize(rows=None, window=5, group_by="pattern", metric="auto"):
    """按维度统计胜率/收益/回撤。

    metric=auto：有成熟样本则用窗口收益，否则降级用实时浮盈（标注 float）。
    """
    rows = _load() if rows is None else rows
    fn = GROUP_FNS.get(group_by, GROUP_FNS["pattern"])
    has_mature = any(len(r.get("daily", []) or []) >= window for r in rows)
    if metric == "auto":
        metric = "ret" if has_mature else "float"
    groups = defaultdict(list)
    for r in rows:
        if metric == "ret":
            if len(r.get("daily", []) or []) < window:
                continue
            v = r.get(f"ret_{window}d")
        else:
            v = r.get("float_pnl")
        if v is None:
            continue
        groups[str(fn(r))].append(r)

    out = []
    for key, items in groups.items():
        if metric == "ret":
            rets = [float(x[f"ret_{window}d"]) for x in items]
        else:
            rets = [float(x["float_pnl"]) for x in items]
        wins = [x for x in rets if x > 0]
        strict = [x for x in rets if x > 2]
        losses = [x for x in rets if x <= 0]
        dds = [float(x["max_dd"]) for x in items if x.get("max_dd") is not None]
        avg_w = float(np.mean(wins)) if wins else 0.0
        avg_l = float(np.mean(losses)) if losses else 0.0
        out.append(dict(
            group=key, metric=metric, n=len(items),
            win_rate=round(len(wins) / len(items) * 100, 1),
            strict_win=round(len(strict) / len(items) * 100, 1),
            avg_ret=round(float(np.mean(rets)), 2),
            avg_win=round(avg_w, 2),
            avg_loss=round(avg_l, 2),
            pl_ratio=round(abs(avg_w / avg_l), 2) if avg_l else None,
            avg_dd=round(float(np.mean(dds)), 2) if dds else None,
            worst_dd=round(float(min(dds)), 2) if dds else None,
            stop_rate=round(sum(1 for x in items if x.get("hit_stop"))
                            / len(items) * 100, 1),
        ))
    return sorted(out, key=lambda x: -x["n"])


def equity(rows=None, window=5):
    """组合净值曲线：成熟信号按日等权平均。"""
    rows = _load() if rows is None else rows
    by_date = defaultdict(list)
    for r in rows:
        daily = r.get("daily", []) or []
        dates = r.get("ret_dates", []) or []
        if len(daily) < window:
            continue
        for d, x in zip(dates[:window], daily[:window]):
            by_date[d].append(float(x) / 100.0)
    nav, peak, mdd = 1.0, 1.0, 0.0
    curve = []
    for d in sorted(by_date):
        day_ret = float(np.mean(by_date[d]))
        nav *= 1 + day_ret
        peak = max(peak, nav)
        mdd = min(mdd, nav / peak - 1)
        curve.append(dict(date=d, nav=round(nav, 4),
                          dd=round(mdd * 100, 2)))
    return dict(curve=curve, final_nav=round(nav, 4),
                max_dd=round(mdd * 100, 2), days=len(curve))


def overview(rows=None, window=5):
    rows = _load() if rows is None else rows
    settled = [r for r in rows if r.get("filled")]
    mature = [r for r in settled if len(r.get("daily", []) or []) >= window]
    eq = equity(rows, window)
    floats = [float(r["float_pnl"]) for r in rows
              if r.get("float_pnl") is not None]
    return dict(total=len(rows), settled=len(settled), mature=len(mature),
                window=window, final_nav=eq["final_nav"],
                max_dd=eq["max_dd"], trade_days=eq["days"],
                floating=len(floats),
                avg_float=round(float(np.mean(floats)), 2) if floats else None)


# ---------------------------------------------------------------- 渲染
def render_text(rows=None, window=5, group_by="pattern", metric="auto"):
    rows = _load() if rows is None else rows
    ov = overview(rows, window)
    stats = summarize(rows, window, group_by, metric)
    tag = "实时浮盈" if stats and stats[0]["metric"] == "float" else f"窗口{window}日收益"
    lines = [f"绩效台账（{tag} · 分组 {group_by}）",
             f"信号 {ov['total']} 条 / 已回填 {ov['settled']} / 成熟 {ov['mature']}",
             f"组合净值 {ov['final_nav']}  最大回撤 {ov['max_dd']}%  "
             f"交易天数 {ov['trade_days']}",
             (f"未成熟 {ov['floating']} 条  平均浮动盈亏 {ov['avg_float']}%"
              if ov["floating"] else ""),
             ""]
    if not stats:
        lines.append("暂无样本，先运行 perf --import-pool / scan 积累信号。")
        return "\n".join(lines)
    is_float = bool(stats and stats[0]["metric"] == "float")
    hdr = ("分组", "样本", "上涨%" if is_float else "胜率%",
           "涨>2%" if is_float else "严格%", "均收益%", "盈亏比",
           "均回撤%", "最差%", "止损%")
    lines.append("{:<12}{:>6}{:>8}{:>8}{:>10}{:>8}{:>10}{:>8}{:>8}".format(*hdr))
    for s in stats:
        lines.append("{:<12}{:>6}{:>8}{:>8}{:>10}{:>8}{:>10}{:>8}{:>8}".format(
            s["group"][:12], s["n"], s["win_rate"], s["strict_win"],
            s["avg_ret"], s["pl_ratio"] if s["pl_ratio"] is not None else "-",
            s["avg_dd"] if s["avg_dd"] is not None else "-",
            s["worst_dd"] if s["worst_dd"] is not None else "-",
            s["stop_rate"]))
    return "\n".join(lines)


def render_html(rows=None, window=5, group_by="pattern",
                out="绩效台账.html", metric="auto"):
    rows = _load() if rows is None else rows
    ov = overview(rows, window)
    stats = summarize(rows, window, group_by, metric)
    tag = "实时浮盈" if stats and stats[0]["metric"] == "float" else f"窗口{window}日收益"
    eq = equity(rows, window)
    curve = eq["curve"]

    # SVG 净值曲线（不依赖 matplotlib，避免中文字体问题）
    w, h = 900, 260
    if curve:
        vals = [c["nav"] for c in curve]
        lo, hi = min(vals + [1.0]), max(vals + [1.0])
        span = max(hi - lo, 0.01)
        pts = " ".join(
            f"{40 + i * (w - 60) / max(len(curve) - 1, 1):.1f},"
            f"{h - 30 - (c['nav'] - lo) / span * (h - 60):.1f}"
            for i, c in enumerate(curve))
        base_y = h - 30 - (1.0 - lo) / span * (h - 60)
        svg = (f'<svg viewBox="0 0 {w} {h}" width="100%" '
               f'style="background:#0f172a;border-radius:8px">'
               f'<line x1="40" y1="{base_y:.1f}" x2="{w-20}" y2="{base_y:.1f}" '
               f'stroke="#64748b" stroke-dasharray="4 4"/>'
               f'<polyline points="{pts}" fill="none" stroke="#22d3ee" '
               f'stroke-width="2"/></svg>')
    else:
        svg = '<p style="color:#94a3b8">暂无净值数据</p>'

    trs = "".join(
        f"<tr><td>{s['group']}</td><td>{s['n']}</td>"
        f"<td>{s['win_rate']}</td><td>{s['strict_win']}</td>"
        f"<td>{s['avg_ret']}</td>"
        f"<td>{s['pl_ratio'] if s['pl_ratio'] is not None else '-'}</td>"
        f"<td>{s['avg_dd'] if s['avg_dd'] is not None else '-'}</td>"
        f"<td>{s['worst_dd'] if s['worst_dd'] is not None else '-'}</td>"
        f"<td>{s['stop_rate']}</td></tr>" for s in stats)

    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>主升浪选股 · 绩效台账</title><style>
body{{background:#0b1120;color:#e2e8f0;font-family:system-ui,-apple-system,sans-serif;margin:24px}}
h1{{font-size:22px}} .sub{{color:#94a3b8;font-size:13px;margin-bottom:20px}}
.cards{{display:flex;gap:14px;flex-wrap:wrap;margin-bottom:22px}}
.card{{background:#111c33;border:1px solid #1e293b;border-radius:10px;padding:14px 18px;min-width:150px}}
.card b{{display:block;font-size:24px;color:#22d3ee;margin-top:4px}}
table{{width:100%;border-collapse:collapse;background:#111c33;border-radius:8px;overflow:hidden}}
th,td{{padding:9px 12px;text-align:right;border-bottom:1px solid #1e293b;font-size:13px}}
th:first-child,td:first-child{{text-align:left}} th{{background:#1e293b;color:#cbd5e1}}
h2{{font-size:16px;margin:26px 0 10px}}
.note{{color:#94a3b8;font-size:12px;line-height:1.7;margin-top:18px}}
</style></head><body>
<h1>主升浪选股 · 绩效台账</h1>
<div class="sub">指标 {tag} · 分组维度 {group_by} · 生成于 {time.strftime('%Y-%m-%d %H:%M')}</div>
<div class="cards">
<div class="card">信号总数<b>{ov['total']}</b></div>
<div class="card">已回填<b>{ov['settled']}</b></div>
<div class="card">成熟样本<b>{ov['mature']}</b></div>
<div class="card">组合净值<b>{ov['final_nav']}</b></div>
<div class="card">最大回撤<b>{ov['max_dd']}%</b></div>
<div class="card">未成熟浮盈<b>{ov['avg_float'] if ov['avg_float'] is not None else '-'}%</b></div>
</div>
<h2>分组胜率与回撤（{tag}）</h2>
<table><tr><th>分组</th><th>样本</th>
<th>{'上涨%' if tag == '实时浮盈' else '胜率%'}</th>
<th>{'涨&gt;2%' if tag == '实时浮盈' else '严格%'}</th><th>均收益%</th>
<th>盈亏比</th><th>均回撤%</th><th>最差%</th><th>止损%</th></tr>{trs}</table>
<h2>组合净值曲线（{window} 日等权）</h2>{svg}
<p class="note">口径：胜率=窗口收益&gt;0；严格胜率=窗口收益&gt;2%；单笔回撤=入场后10日内最低价相对入场价；
组合净值为等权日收益累计，未计交易成本与仓位差异，仅供参数对比参考。</p>
</body></html>"""
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    return os.path.abspath(out)
