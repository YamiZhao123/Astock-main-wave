# -*- coding: utf-8 -*-
"""
主升浪策略（区间评分版）

与旧版硬阈值的区别：
  1. 每个条件由单一阈值改为区间 (low, ideal, high)，得分 0~1 连续过渡
  2. 使用加权总分代替“全满足才入选”，避免边界附近被一刀切
  3. 权重与区间随大盘环境自动切换（强势/震荡/弱势），见 config.py / market.py

模式：
  main_wave —— 主升浪（趋势 + 动量 + 量能 + 突破 + 风控）
  ma5       —— 沿5日线趋势上涨（基础模式）
"""
import numpy as np
import pandas as pd

from . import config as cfgmod

MODE_MA5 = "ma5"
MODE_MAIN_WAVE = "main_wave"


def _slope_pct(ma, n=5):
    base = ma[-(n + 1)]
    if np.isnan(base) or base <= 0:
        return 0.0
    return (ma[-1] / base - 1) * 100.0


def _rsi(closes, n=14):
    diff = np.diff(closes[-(n + 1):])
    up = diff[diff > 0].sum() / max(len(diff), 1)
    down = -diff[diff < 0].sum() / max(len(diff), 1)
    if up + down == 0:
        return 50.0
    return 100.0 * up / (up + down)


def _macd_state(closes):
    """返回 (状态字符串, 是否金叉向上)。状态: 零上金叉/零下金叉/零上死叉/零下死叉"""
    c = pd.Series(closes)
    ema12 = c.ewm(span=12, adjust=False).mean()
    ema26 = c.ewm(span=26, adjust=False).mean()
    diff = ema12 - ema26
    dea = diff.ewm(span=9, adjust=False).mean()
    d_now, d_prev = diff.iloc[-1], diff.iloc[-2]
    e_now, e_prev = dea.iloc[-1], dea.iloc[-2]
    golden = d_now > e_now
    above0 = e_now > 0
    rising = d_now >= d_prev
    state = ("零上" if above0 else "零下") + ("金叉" if golden else "死叉")
    return state, golden and rising


def _ground_volume(vols, look=20):
    """地量确认：近 look 日内出现过成交量 <= 60日均量*0.5 的地量日。
    返回 (是否地量, 距今天数)"""
    v60 = vols[-60:].mean() if len(vols) >= 60 else vols.mean()
    seg = vols[-look:]
    idx = np.where(seg <= v60 * 0.5)[0]
    if len(idx) == 0:
        return False, -1
    return True, look - 1 - int(idx[-1])


def _contiguous_volume(vols, base=5, n=3):
    """连续 n 日放量确认（模式A核心形态：窄幅蓄势后连续放量、量价齐升）。

    对最近 n 日，逐日计算 vol[i-1] / 前 base 日均量，取最小倍数作为
    "连续放量倍数" —— 要求每一天都达到阈值，避免单日脉冲冒充。
    返回 (连续倍数min, 是否连续递增)
    """
    if len(vols) < n + base:
        return 0.0, False
    ratios = []
    for k in range(n):
        idx = len(vols) - n + k
        prev = vols[idx - base:idx].mean()
        ratios.append(vols[idx] / prev if prev > 0 else 0.0)
    contiguous = min(ratios)
    increasing = all(ratios[i] <= ratios[i + 1] for i in range(n - 1))
    return round(contiguous, 2), increasing


def _narrow_range(closes, n=20, max_amp=12.0):
    """前期窄幅运行确认：过去 n 日振幅是否不大（为"突然放量"做铺垫）。
    返回 (振幅%, 是否窄幅)"""
    if len(closes) < n + 1:
        return 0.0, False
    seg = closes[-n - 1:-1]   # 不含今日（今日是突破日）
    lo, hi = seg.min(), seg.max()
    if lo <= 0:
        return 0.0, False
    amp = (hi - lo) / lo * 100
    return round(amp, 2), amp <= max_amp


def analyze(recs, float_cap=None):
    """计算指标。recs: [(date, open, high, low, close, vol, amt), ...]
    float_cap: 流通市值(亿元)，用于市值-量能联动，None 时不启用"""
    closes = np.array([r[4] for r in recs], dtype=float)
    vols = np.array([r[5] for r in recs], dtype=float)
    if len(closes) < 25:
        return None
    ser = pd.Series(closes)
    ma5 = ser.rolling(5).mean().values
    ma10 = ser.rolling(10).mean().values
    ma20 = ser.rolling(20).mean().values
    vol5 = pd.Series(vols).rolling(5).mean().values
    if any(np.isnan(m[-1]) for m in (ma5, ma10, ma20, vol5)):
        return None

    close = closes[-1]
    dev5 = (close / ma5[-1] - 1) * 100.0
    dev20 = (close / ma20[-1] - 1) * 100.0
    slope5 = _slope_pct(ma5)
    slope20 = _slope_pct(ma20)
    above5 = sum(1 for i in range(1, 6) if closes[-i] >= ma5[-i])
    vol_ratio = vols[-1] / vol5[-1] if vol5[-1] > 0 else 0.0
    high20 = closes[-20:].max()
    near_high = close / high20 * 100.0
    rsi14 = _rsi(closes)
    macd_state, macd_up = _macd_state(closes)
    is_ground, ground_days = _ground_volume(vols)
    cont_vol, cont_increasing = _contiguous_volume(vols)
    narrow_amp, is_narrow = _narrow_range(closes)

    # 趋势结构：完整多头排列=1，部分排列=0.5，站上MA20=0.25，否则0
    if close > ma5[-1] > ma10[-1] > ma20[-1]:
        bull = 1.0
    elif close > ma5[-1] > ma10[-1]:
        bull = 0.7
    elif close > ma20[-1]:
        bull = 0.4
    else:
        bull = 0.0

    return dict(
        close=round(close, 2), ma5=round(ma5[-1], 2), ma10=round(ma10[-1], 2),
        ma20=round(ma20[-1], 2), dev5=round(dev5, 2), dev20=round(dev20, 2),
        slope5=round(slope5, 2), slope20=round(slope20, 2),
        above5=above5, day_up=bool(closes[-1] > closes[-2]),
        day_chg=round((closes[-1] / closes[-2] - 1) * 100.0, 2),
        vol_ratio=round(vol_ratio, 2), near_high=round(near_high, 1),
        bull=bull, rsi=round(rsi14, 1), macd=macd_state, macd_up=macd_up,
        ground=bool(is_ground), ground_days=ground_days,
        cont_vol=cont_vol, cont_increasing=cont_increasing,
        narrow_amp=narrow_amp, is_narrow=is_narrow,
        float_cap=float_cap,
        close_series=closes[-30:].tolist(),
        ma5_series=ma5[-30:].tolist(), ma20_series=ma20[-30:].tolist(),
    )


def score_of(a, cfg=None, mode=MODE_MAIN_WAVE):
    """综合评分 0~100。cfg 为 StrategyConfig，None 时用震荡市场默认配置"""
    if a is None:
        return 0.0
    c = cfg or cfgmod.get_config("neutral")
    bs = cfgmod.band_score

    if mode == MODE_MA5:
        s = (bs(a["slope5"], c.slopes) * 40
             + bs(a["dev5"], c.dev5) * 30
             + a["above5"] / 5.0 * 20
             + bs(a["day_chg"], (0.0, 3.0, 8.0)) * 10)
        return round(s, 1)

    # 市值-量能联动：按流通市值调整量比区间与量能权重
    vol_band, w_bonus = cfgmod.cap_tier(a.get("float_cap"))
    weights = dict(c.weights)
    weights["volume"] = weights.get("volume", 20) + w_bonus

    # 【模式A重写】量能主判据 = 连续3日放量倍数（窄幅蓄势后突然连续放量），
    # 阈值由 adaptive.get_vol_mult() 动态提供（命中>200收紧 / <1放松）
    from . import adaptive
    mult = adaptive.get_vol_mult()
    cont_band = (mult * 0.8, mult, mult * 2.5)   # 以动态倍数为理想值
    cont_score = bs(a.get("cont_vol", 0), cont_band)

    parts = {
        "trend": a["bull"],
        "momentum": (bs(a["slope5"], c.slopes) + bs(a["slope20"], c.slopes)) / 2,
        "breakout": bs(a["near_high"], c.near_high),
        "volume": cont_score,                       # 连续放量替代单日量比
        "safety": bs(a["dev20"], c.dev20, reverse=True),
    }
    total = sum(weights.get(k, 0) * v for k, v in parts.items())

    # 加分项（封顶100）：
    #   +5 窄幅蓄势（前期振幅不大，符合"长期窄幅运行后突然放量"）
    #   +3 连续放量递增（台阶式抬升，非单日脉冲）
    #   +3 地量确认 / MACD零上金叉
    bonus = 0.0
    if a.get("is_narrow"):
        bonus += 5.0
    if a.get("cont_increasing"):
        bonus += 3.0
    if a.get("ground"):
        bonus += 3.0
    if a.get("macd_up") and a.get("macd", "").startswith("零上"):
        bonus += 3.0
    return round(min(total + bonus, 100.0), 1)


def judge(a, cfg=None, mode=MODE_MAIN_WAVE):
    """区间评分制判定：总分达标 + 底线条件。

    模式A新增硬门槛（用户定义）：连续3日放量达标 + 站上MA20。
    窄幅蓄势(is_narrow)为加分而非强制，避免过严漏票。
    """
    if a is None:
        return False
    c = cfg or cfgmod.get_config("neutral")
    if c.require_above_ma20 and a["close"] <= a["ma20"]:
        return False
    if mode == MODE_MA5:
        return (a["dev5"] > 0 and a["slope5"] > 0 and a["above5"] >= 4
                and a["day_up"])
    # 【模式A】连续放量硬门槛：adaptive 倍数下限
    from . import adaptive
    mult = adaptive.get_vol_mult()
    if a.get("cont_vol", 0) < mult * 0.8:
        return False
    return score_of(a, c, mode) >= c.entry_score


# 兼容旧接口
def is_up_along_ma5(a):
    return a is not None and a["dev5"] > 0 and a["slope5"] > 0 and a["above5"] >= 4 and a["day_up"]


def is_main_wave(a):
    return a is not None and judge(a, cfgmod.get_config("neutral"), MODE_MAIN_WAVE)
