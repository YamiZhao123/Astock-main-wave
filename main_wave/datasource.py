# -*- coding: utf-8 -*-
"""
数据源模块：同花顺日K线、腾讯实时行情、akshare 板块/个股列表
"""
import re
import json
import time
import requests

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")
}

KLINE_URL = "https://d.10jqka.com.cn/v4/line/{prefix}_{code}/01/last.js"


def get_kline(prefix, code, max_retry=4, timeout=10):
    """获取日K线。

    prefix: "hs"=个股, "bk"=板块(行业881xxx/概念885xxx)
    返回 (名称, [(日期, 开, 高, 低, 收, 量, 额), ...]) 或 None
    K线原始格式: 日期,开,高,低,收,量,额
    """
    url = KLINE_URL.format(prefix=prefix, code=code)
    for _ in range(max_retry):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code != 200:
                return None
            m = re.search(r"\((.*)\)", r.text, re.S)
            if not m:
                return None
            obj = json.loads(m.group(1))
            data = obj.get("data", "")
            recs = []
            for row in data.split(";"):
                p = row.split(",")
                if len(p) >= 5:
                    try:
                        vol = float(p[5]) if len(p) > 5 and p[5] else 0.0
                        amt = float(p[6]) if len(p) > 6 and p[6] else 0.0
                        recs.append((p[0], float(p[1]), float(p[2]),
                                     float(p[3]), float(p[4]), vol, amt))
                    except ValueError:
                        pass
            if len(recs) < 12:
                return None
            return obj.get("name", ""), recs
        except Exception:
            time.sleep(0.4)
    return None


def tencent_quotes(codes, batch=80, timeout=20):
    """腾讯实时行情。

    返回 {code: {chg: 涨跌幅%, price: 现价, float_cap: 流通市值(亿), total_cap: 总市值(亿)}}
    字段44=总市值、45=流通市值（单位亿元），缺失时为 None
    """
    res = {}
    for i in range(0, len(codes), batch):
        seg = codes[i:i + batch]
        q = "".join(("sh" if c[0] in "69" else "sz") + c + "," for c in seg)
        try:
            r = requests.get("https://qt.gtimg.cn/q=" + q.rstrip(","), headers=HEADERS, timeout=timeout)
            r.encoding = "gbk"
            for line in r.text.strip().split("\n"):
                p = line.split("~")
                if len(p) > 32 and p[2]:
                    try:
                        fc = float(p[45]) if len(p) > 45 and p[45] else None
                        tc = float(p[44]) if len(p) > 44 and p[44] else None
                        res[p[2]] = {"chg": float(p[32]), "price": float(p[3]),
                                     "float_cap": fc, "total_cap": tc}
                    except ValueError:
                        pass
        except Exception:
            time.sleep(0.5)
    return res


def get_all_a_codes():
    """akshare 获取全A代码与名称，返回 [(code, name), ...]"""
    import warnings
    warnings.filterwarnings("ignore")
    import akshare as ak
    df = ak.stock_info_a_code_name()
    return list(zip(df["code"].astype(str), df["name"].astype(str)))


def get_industry_boards():
    """同花顺行业板块列表，返回 [(code(881xxx), name), ...]"""
    import warnings
    warnings.filterwarnings("ignore")
    import akshare as ak
    df = ak.stock_board_industry_name_ths()
    return [(str(c), n) for n, c in zip(df["name"], df["code"])]


def get_concept_boards():
    """同花顺概念指数代码(885xxx)，返回 [(code, None), ...]，名称由K线接口反查"""
    r = requests.get("https://q.10jqka.com.cn/gn/", headers=HEADERS, timeout=15)
    r.encoding = "gbk"
    codes = sorted(set(re.findall(r"885\d{3}", r.text)))
    return [(c, None) for c in codes]
