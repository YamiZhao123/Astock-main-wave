# -*- coding: utf-8 -*-
"""宏观数据抓取：akshare 宏观预期差 + 新浪商品 + 美股指数

所有接口带缓存与容错，单点失败返回 None 而不中断主流程。
"""
import re
import requests
import pandas as pd
import akshare as ak

from ..config import CACHE_TTL, HF_SYMBOLS, MacroSeries
from . import cache

_HEADERS = {"Referer": "https://finance.sina.com.cn",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
_HF_URL = "https://hq.sinajs.cn/list={}"


def _num(v):
    """清洗 akshare 数值（可能是 '3.5%' / '1,234' / NaN）"""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace("%", "").replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def fetch_macro_series(name: str, n: int = 12):
    """返回最近 n 期 [{date, actual, forecast, previous, surprise}]。
    surprise = (实际-预期)/|预期|*100 —— 宏观数据看预期差而非绝对值。
    """
    key = f"macro_{name}_{n}"
    hit = cache.get(key, CACHE_TTL["macro"])
    if hit is not None:
        return hit
    fn_name = MacroSeries.get(name)
    if not fn_name:
        return None
    try:
        df = getattr(ak, fn_name)()
        # 最新一期常为「已排期未公布」(今值=NaN)，先剔除再取最近 n 期
        df = df[df["今值"].apply(lambda v: _num(v) is not None)]
        out = []
        for _, r in df.tail(n).iterrows():
            actual, forecast, previous = _num(r.get("今值")), _num(r.get("预测值")), _num(r.get("前值"))
            surprise = None
            if actual is not None and forecast not in (None, 0):
                surprise = round((actual - forecast) / abs(forecast) * 100, 2)
            out.append({"date": str(r.get("日期")), "actual": actual,
                        "forecast": forecast, "previous": previous,
                        "surprise": surprise})
        cache.put(key, out)
        return out
    except Exception:
        return None


def fetch_hf_quotes():
    """新浪外盘商品：返回 {name: {price, prev_settle, chg_pct, high, low, date}}"""
    key = "hf_quotes"
    hit = cache.get(key, CACHE_TTL["market"])
    if hit is not None:
        return hit
    codes = ",".join(HF_SYMBOLS.values())
    try:
        r = requests.get(_HF_URL.format(codes), headers=_HEADERS, timeout=10)
        text = r.content.decode("gbk", errors="ignore")
        out = {}
        for line in text.splitlines():
            m = re.match(r'var hq_str_(\w+)="(.*)";', line.strip())
            if not m or not m.group(2):
                continue
            code, payload = m.group(1), m.group(2)
            p = payload.split(",")
            if len(p) < 9:
                continue
            price, prev = _num(p[0]), _num(p[7])
            chg = round((price - prev) / prev * 100, 2) if price and prev else None
            name = p[13] if len(p) > 13 else code
            out[code] = {"name": name, "price": price, "prev_settle": prev,
                         "chg_pct": chg, "high": _num(p[4]), "low": _num(p[5]),
                         "date": p[12] if len(p) > 12 else ""}
        cache.put(key, out)
        return out
    except Exception:
        return None


def fetch_us_index(symbol=".SOX", n=30):
    """美股指数日线：返回 [{date, close}]"""
    key = f"us_index_{symbol}_{n}"
    hit = cache.get(key, CACHE_TTL["market"])
    if hit is not None:
        return hit
    try:
        df = ak.index_us_stock_sina(symbol=symbol)
        out = [{"date": str(r["date"]), "close": float(r["close"])}
               for _, r in df.tail(n).iterrows()]
        cache.put(key, out)
        return out
    except Exception:
        return None


def fetch_all():
    """一次性拿齐 P1 所需数据，供评分引擎使用"""
    return {
        "macro": {name: fetch_macro_series(name) for name in MacroSeries},
        "hf": fetch_hf_quotes() or {},
        "sox": fetch_us_index(".SOX", 30),
        "nasdaq": fetch_us_index(".IXIC", 30),
    }
