# -*- coding: utf-8 -*-
"""
模式B 斐波那契二浪（0.618回踩 + 箱体震荡 + 放量突破）
模式C 快速洗盘（前期急涨 + 极速下跌 + 踩10日线企稳）

判定为硬条件（全满足才入选），评分为形态质量分（用于排序与对比）。
数据输入与 strategy.analyze 一致：recs = [(date, open, high, low, close, vol, amt), ...]
"""
import numpy as np
import pandas as pd


def _ma(values, n):
    s = pd.Series(values)
    return s.rolling(n).mean().values


def _clean(d):
    """np 数值 → Python float，保证 JSON/HTML 可序列化"""
    return {k: (float(v) if isinstance(v, (np.floating, np.integer)) else v)
            for k, v in d.items()}


def _limit_up_pct(code):
    """涨停幅度：创业板/科创板20%，ST按名称另行处理，默认10%"""
    if code.startswith("30") or code.startswith("68"):
        return 19.9
    return 9.9


def analyze_pattern_b(recs, code="", cfg=None):
    """模式B 斐波那契二浪：涨过一轮 → 持续消化 → 回踩0.618附近 → 箱体震荡 →【向上突破】。

    回踩0.618与箱体震荡是【已发生的历史动作】，用于确认支撑有效、蓄势充分；
    入场条件是最后一根【放量突破阳线】，入场当日必须上涨，不要求跌幅。

    回踩位浮动（用户口径）：0.618 ±10%，即 fib_ratio ∈ [0.556, 0.680]。
    在窗口内搜索落在浮动区间内的支撑位，取与近期低点最接近者作为实际回踩位。

    硬条件：
      1. 前期大涨：60日内 最高/最低 - 1 > 30%
      2. 回踩支撑：存在 fib_ratio∈[0.556,0.680] 使支撑位被近5日最低收盘触及(±4%)
      3. 箱体震荡：近20日(收盘价振幅) < 8% 且近10日 < 12%
      4. 放量突破【买点】：今日量 > 5日均量*2 且 今日涨幅 > 4% 且收阳
    返回 (info, score) 或 None
    """
    if len(recs) < 70:
        return None
    highs = np.array([r[2] for r in recs])
    lows = np.array([r[3] for r in recs])
    closes = np.array([r[4] for r in recs])
    vols = np.array([r[5] for r in recs])

    # 1) 前期波段（窗口内高低点）
    w = 60
    hh = highs[-w:].max()
    ll = lows[-w:].min()
    rally = hh / ll - 1.0
    if rally <= 0.30:
        return None
    # 高点应在波段前段/中段（回踩才有意义）：高点距今日 >= 8 日
    hi_idx = len(highs) - w + int(np.argmax(highs[-w:]))
    if len(highs) - hi_idx < 8:
        return None

    # 2) 回踩支撑：0.618±10% 浮动区间内搜索最贴合近期低点的斐波那契位
    c5min = closes[-5:].min()
    best_fib, best_dev, best_ratio = None, 1e9, None
    for ratio in np.arange(0.556, 0.681, 0.005):  # 0.618 ±10%
        cand = hh - (hh - ll) * float(ratio)
        if cand <= 0:
            continue
        dev = abs(c5min / cand - 1)
        if dev <= 0.04 and dev < best_dev:        # ±4% 容差内取最贴合
            best_fib, best_dev, best_ratio = cand, dev, float(ratio)
    if best_fib is None:
        return None
    fib = best_fib

    # 3) 箱体震荡：剔除突破日，衡量突破前的横盘质量
    rng20 = (closes[-21:-1].max() - closes[-21:-1].min()) / closes[-21:-1].min() * 100
    rng10 = (closes[-11:-1].max() - closes[-11:-1].min()) / closes[-11:-1].min() * 100
    if rng20 >= 8.0 or rng10 >= 12.0:
        return None

    # 4) 放量突破
    vol5 = vols[-6:-1].mean()
    if vol5 <= 0:
        return None
    vol_burst = vols[-1] / vol5
    chg = (closes[-1] / closes[-2] - 1) * 100
    if vol_burst < 2.0 or chg <= 4.0 or closes[-1] <= closes[-2]:
        return None

    # 形态质量评分（0~100）：回踩精度25 + 箱体质量25 + 放量强度30 + 波段质量20
    fib_dev = abs(c5min / fib - 1) * 100          # 距支撑偏差%
    s_touch = max(0.0, 1.0 - fib_dev / 4.0) * 25
    s_box = max(0.0, 1.0 - rng20 / 8.0) * 15 + max(0.0, 1.0 - rng10 / 12.0) * 10
    s_vol = min(vol_burst / 3.5, 1.0) * 30
    s_rally = min(rally / 0.8, 1.0) * 20
    score = round(s_touch + s_box + s_vol + s_rally, 1)

    info = dict(
        pattern="B", fib=round(fib, 2), fib_ratio=round(best_ratio, 3),
        fib_dev=round(fib_dev, 2),
        rally=round(rally * 100, 1), box20=round(rng20, 1), box10=round(rng10, 1),
        vol_burst=round(vol_burst, 2), chg=round(chg, 2),
        close=round(closes[-1], 2), vol5=round(vol5, 2),
        close_series=closes[-30:].tolist(),
        stop_line=round(fib * 0.96, 2),  # 破位止损参考
    )
    return _clean(info), float(score)


def analyze_pattern_c(recs, code="", cfg=None):
    """模式C 快速洗盘：极速上涨（密集涨停）→ 极速下跌 → 踩10日线企稳（观察买点）。

    一轮极速上涨（密集涨停板）后极速下跌，属于快速洗盘形态。
    【涨停板密集】为硬条件，确保捕捉的是急涨急跌而非普通回调。

    硬条件：
      0. 妖股特征：前期15日内涨停板数 >= 2 或 一字板 >= 1（硬门槛）
      1. 前期大涨：10日前收盘 → 近10日最高 涨幅 > 25%
      2. 急跌：近2日累计跌幅 > 12%，或单日跌幅 <= -9.5%（近似跌停）
      3. 乖离：今日收盘 < MA5（回调中）
      4. 踩线不破：盘中最低在 MA10 +3% 以内，收盘未深破（-2%以内）
      5. 趋势未坏：MA20 向上（MA20 > 前5日MA20）
    加分：一字板数量、涨停数量越多分越高
    返回 (info, score) 或 None
    """
    if len(recs) < 40:
        return None
    opens = np.array([r[1] for r in recs])
    highs = np.array([r[2] for r in recs])
    lows = np.array([r[3] for r in recs])
    closes = np.array([r[4] for r in recs])
    vols = np.array([r[5] for r in recs])

    limit = _limit_up_pct(code)

    # 0) 妖股硬门槛：前期15日内涨停板 >= 2 或 一字板 >= 1
    #    先统计涨停/一字板（统一窗口，供硬条件与评分复用）
    limit_days, one_word = 0, 0
    for i in range(max(1, len(closes) - 15), len(closes)):
        prev = closes[i - 1]
        if prev > 0 and (closes[i] / prev - 1) * 100 >= limit:
            limit_days += 1
            if highs[i] == lows[i]:      # 一字板
                one_word += 1
    if limit_days < 2 and one_word < 1:
        return None

    # 1) 前期大涨
    high10 = highs[-10:].max()
    base = closes[-10] if len(closes) > 10 else closes[0]
    if base <= 0 or high10 / base - 1 <= 0.25:
        return None

    # 2) 急跌充分（满足其一）：2日累计>12% / 单日跌停级 / 有涨停且3日累计>10%
    chg1 = (closes[-2] / closes[-3] - 1) * 100 if len(closes) >= 3 else 0
    chg2 = (closes[-1] / closes[-2] - 1) * 100
    cum2 = (closes[-1] / closes[-3] - 1) * 100 if len(closes) >= 3 else 0
    cum3 = (closes[-1] / closes[-4] - 1) * 100 if len(closes) >= 4 else 0
    crash = (cum2 <= -12.0 or chg1 <= -9.5 or chg2 <= -9.5
             or (limit_days >= 1 and cum3 <= -10.0))
    if not crash:
        return None

    # 3) 收盘低于MA5
    ma5 = _ma(closes, 5)
    ma10 = _ma(closes, 10)
    ma20 = _ma(closes, 20)
    if np.isnan(ma5[-1]) or np.isnan(ma10[-1]) or np.isnan(ma20[-1]):
        return None
    if closes[-1] >= ma5[-1]:
        return None

    # 4) 回踩10日线：盘中触及 MA10 附近（+3%以内），收盘未深跌破线（-2%以内）
    low_dev = (lows[-1] / ma10[-1] - 1) * 100
    close_dev = (closes[-1] / ma10[-1] - 1) * 100
    if low_dev > 3.0 or close_dev < -2.0:
        return None

    # 5) MA20 向上
    ma20_prev = ma20[-6]
    if np.isnan(ma20_prev) or ma20[-1] <= ma20_prev:
        return None

    # 涨停/一字板统计已在开头完成（硬条件+评分复用），此处直接用

    # 形态质量评分（0~100）：踩线精度30 + 前期动能25 + 急跌充分25 + 缩量企稳20
    s_touch = max(0.0, 1.0 - abs(close_dev) / 2.5) * 30
    s_rally = min((high10 / base - 1) / 0.5, 1.0) * 25
    s_crash = min(abs(min(cum2, cum3)) / 15.0, 1.0) * 25
    vol5 = vols[-6:-1].mean()
    vol_ratio = vols[-1] / vol5 if vol5 > 0 else 1.0
    # 回踩日缩量更佳（抛压衰竭），保留放量反包的可能
    s_stab = (max(0.0, 1.0 - vol_ratio / 1.5) if vol_ratio < 1.0 else 0.4) * 20
    s_bonus = min(one_word * 5 + limit_days * 2, 10)
    score = round(min(s_touch + s_rally + s_crash + s_stab + s_bonus, 100), 1)

    info = dict(
        pattern="C", rally=round((high10 / base - 1) * 100, 1),
        cum_drop=round(min(cum2, cum3), 1), chg_today=round(chg2, 2),
        ma5=round(ma5[-1], 2), ma10=round(ma10[-1], 2), ma20=round(ma20[-1], 2),
        touch_dev=round(low_dev, 2), close_dev=round(close_dev, 2),
        vol_ratio=round(vol_ratio, 2),
        limit_days=limit_days, one_word=one_word,
        close=round(closes[-1], 2),
        close_series=closes[-30:].tolist(),
        ma5_series=ma5[-30:].tolist(), ma10_series=ma10[-30:].tolist(),
        stop_line=round(ma10[-1] * 0.97, 2),  # 收盘跌破10日线3%止损
    )
    return _clean(info), float(score)


PATTERNS = {
    "A": None,  # 模式A = strategy.judge(main_wave)，在此不重复实现
    "B": analyze_pattern_b,
    "C": analyze_pattern_c,
}
