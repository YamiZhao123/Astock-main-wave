# -*- coding: utf-8 -*-
"""大盘环境识别：基于上证指数均线结构判定 强势/震荡/弱势"""
import warnings

import numpy as np
import pandas as pd


def _index_series(symbol="sh000001"):
    """新浪指数日K（akshare）"""
    import akshare as ak
    warnings.filterwarnings("ignore")
    df = ak.stock_zh_index_daily(symbol=symbol)
    if df is None or len(df) < 70:
        return None
    return df


def detect_regime(index_symbol="sh000001", log=print):
    """返回 (regime, 指标dict)

    判定规则：
      强势：指数站上MA20且MA20>MA60、MA20上行，或近20日涨幅>5%
      弱势：指数跌破MA20且MA20下行，或近20日跌幅>5%
      其余：震荡
    """
    try:
        df = _index_series(index_symbol)
    except Exception as e:
        log(f"[行情识别] 指数获取失败: {e!r}，默认震荡")
        return "neutral", {"error": repr(e)}
    if df is None:
        log("[行情识别] 指数数据不足，默认震荡")
        return "neutral", {"error": "数据不足"}

    close = pd.Series(df["close"].astype(float).values)
    ma20 = close.rolling(20).mean().values
    ma60 = close.rolling(60).mean().values
    last = close.iloc[-1]
    m20, m60 = ma20[-1], ma60[-1]
    if np.isnan(m60):
        return "neutral", {"error": "MA60不可用"}

    slope20 = (m20 / ma20[-6] - 1) * 100 if not np.isnan(ma20[-6]) else 0.0
    ret20 = (last / close.iloc[-21] - 1) * 100 if len(close) > 21 else 0.0
    above20 = last > m20
    bull_stack = m20 > m60

    if (above20 and bull_stack and slope20 > 0) or ret20 > 5:
        regime = "strong"
    elif (not above20 and slope20 < 0) or ret20 < -5:
        regime = "weak"
    else:
        regime = "neutral"

    info = dict(index=last, ma20=round(m20, 2), ma60=round(m60, 2),
                slope20=round(slope20, 2), ret20=round(ret20, 2),
                above20=bool(above20), bull_stack=bool(bull_stack),
                date=str(df["date"].iloc[-1]))
    log(f"[行情识别] {index_symbol} {info['date']} 收{last:.1f} "
        f"MA20={m20:.1f}({slope20:+.2f}%) MA60={m60:.1f} 近20日{ret20:+.2f}% "
        f"→ {regime}")
    return regime, info
