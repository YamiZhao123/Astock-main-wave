# -*- coding: utf-8 -*-
"""风险偏好分引擎

三步合成，拒绝线性拍脑袋：
  1. 一票否决前置（VIX/SOX急跌/金价急升/美元急升）→ 直接防御
  2. 各因子用历史分位标准化（0~100），再按权重加权
  3. 快慢分层：慢变量定基础仓位，快变量定当日节奏；
     支线修正分单独计算并设上限（由事件总线/资金流提供，P1 阶段为 0）
"""
from ..config import (BASE_WEIGHTS, VETO, BULL_LINE, BEAR_LINE, MAX_ADJUST,
                      POSITION_CAP, MODE_PARAMS)
from ..data import cache


def clamp(v, lo=0.0, hi=100.0):
    return max(lo, min(hi, v))


def percentile_score(series, value, reverse=False):
    """value 在历史序列中的分位 → 0~100。reverse=True 表示越小越好。"""
    vals = [x for x in series if x is not None]
    if not vals or value is None:
        return 50.0  # 数据不足给中性，不瞎猜
    s = sorted(vals)
    rank = sum(1 for x in s if x <= value) / len(s) * 100
    return round(100 - rank if reverse else rank, 1)


def _surprise_score(rows, name):
    """宏观预期差 → 风险偏好贡献（0~100）。
    非农/CPI 超预期 = 降息推迟 = 利空；失业率超预期 = 降息预期升温 = 利多。
    """
    if not rows:
        return 50.0, "缺数据"
    s = rows[-1].get("surprise")
    if s is None:
        return 50.0, "预期值缺失"
    direction = -1 if name in ("nonfarm", "cpi") else 1
    raw = direction * s
    score = clamp(50 + raw * 5)  # ±10% 预期差 → ±50 分
    hint = f"预期差{s:+.2f}% ({'利多' if raw > 0 else '利空'})"
    return round(score, 1), hint


def _rate_score(rows):
    """美债利率：上行=流动性收紧=利空（反向分位）"""
    if not rows:
        return 50.0, "缺数据"
    actuals = [r.get("actual") for r in rows if r.get("actual") is not None]
    if len(actuals) < 3:
        return 50.0, "历史不足"
    cur = actuals[-1]
    hist = actuals[-12:-1]
    score = percentile_score(hist, cur, reverse=True)
    delta = round(cur - actuals[-2], 3)
    return score, f"当前{cur} 较上期{delta:+.3f}"


def _commodity_score(hf):
    """金银比 + 铜金比：银强于金、铜强于金 = risk-on"""
    g = hf.get("hf_GC") or {}
    s = hf.get("hf_SI") or {}
    c = hf.get("hf_CAD") or {}
    gc, sc, cc = g.get("chg_pct"), s.get("chg_pct"), c.get("chg_pct")
    if None in (gc, sc, cc):
        return 50.0, "商品数据不足"
    # 银相对金强、铜相对金强 → risk-on；各贡献 50 分基准
    score = clamp(50 + (sc - gc) * 10 + (cc - gc) * 8)
    return round(score, 1), f"金{gc:+.2f}% 银{sc:+.2f}% 铜{cc:+.2f}%"


def _global_score(sox, nasdaq):
    """SOX/纳指近5日动能（相对30日窗口的分位）"""
    scores, hints = [], []
    for label, data in (("SOX", sox), ("纳指", nasdaq)):
        if not data or len(data) < 10:
            continue
        closes = [d["close"] for d in data]
        mom5 = (closes[-1] / closes[-6] - 1) * 100 if len(closes) >= 6 else 0
        hist = []
        for i in range(6, len(closes)):
            hist.append((closes[i] / closes[i - 5] - 1) * 100)
        scores.append(percentile_score(hist, mom5))
        hints.append(f"{label}近5日{mom5:+.2f}%")
    if not scores:
        return 50.0, "指数数据不足"
    return round(sum(scores) / len(scores), 1), " ".join(hints)


def _check_veto(hf, sox):
    """一票否决：任一触发 → 无视加权，直接防御"""
    hits = []
    g = hf.get("hf_GC") or {}
    if g.get("chg_pct") is not None and g["chg_pct"] >= VETO["gold_surge_pct"]:
        hits.append(f"金价单日急升{g['chg_pct']:+.2f}%")
    if sox and len(sox) >= 2:
        d = (sox[-1]["close"] / sox[-2]["close"] - 1) * 100
        if d <= VETO["sox_drop_pct"]:
            hits.append(f"SOX单日急跌{d:+.2f}%")
    # VIX / 美元指数暂无稳定源，预留接口不硬编码
    return hits


def compute(data: dict, adjustment: float = 0.0) -> dict:
    """主入口。返回评分明细、状态、仓位上限、模式参数。"""
    macro, hf = data.get("macro", {}), data.get("hf", {})
    sox, nasdaq = data.get("sox"), data.get("nasdaq")

    veto = _check_veto(hf, sox)

    liq, liq_hint = _rate_score(macro.get("fed_rate"))
    nonfarm, nf_hint = _surprise_score(macro.get("nonfarm"), "nonfarm")
    cpi, cpi_hint = _surprise_score(macro.get("cpi"), "cpi")
    unem, unem_hint = _surprise_score(macro.get("unemployment"), "unemployment")
    expect = round((nonfarm + cpi + unem) / 3, 1)
    cmd, cmd_hint = _commodity_score(hf)
    glob, glob_hint = _global_score(sox, nasdaq)
    funding = 50.0  # 北向/两融源待接入，中性处理

    dims = {"liquidity": liq, "rate_expect": expect, "commodity": cmd,
            "global": glob, "funding": funding}
    base = round(sum(BASE_WEIGHTS[k] * v for k, v in dims.items()), 1)
    adj = max(-MAX_ADJUST, min(MAX_ADJUST, adjustment))
    score = clamp(base + adj)

    if veto:
        state = "防御"
        score = min(score, 35.0)
    elif score >= BULL_LINE:
        state = "进攻"
    elif score < BEAR_LINE:
        state = "防御"
    else:
        state = "中性"

    # 宏观方向：供相位矩阵使用（宏观领先、大盘滞后）
    prev = cache.get("macro_score", 86400)
    delta = round(score - prev, 1) if isinstance(prev, (int, float)) else 0.0
    if score >= BULL_LINE:
        direction = "转弱" if delta < -3 else "强"
    elif score < BEAR_LINE:
        direction = "转强" if delta > 3 else "弱"
    else:
        direction = "转强" if delta > 3 else ("转弱" if delta < -3 else "中性")
    cache.put("macro_score", score)

    return {
        "score": round(score, 1), "base": base, "adjustment": adj,
        "state": state, "direction": direction, "delta": delta,
        "veto": veto, "dimensions": dims,
        "mode_params": MODE_PARAMS[state], "position_cap": POSITION_CAP[state],
        "hints": {"流动性": liq_hint, "非农": nf_hint, "CPI": cpi_hint,
                  "失业率": unem_hint, "商品": cmd_hint, "联动": glob_hint,
                  "资金面": "北向/两融源待接入，按中性50处理"},
    }
