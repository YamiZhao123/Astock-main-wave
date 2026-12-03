# -*- coding: utf-8 -*-
"""
股池管理与信号提醒

三池结构（JSON 持久化，默认 ~/.main_wave/pools.json）：
  candidates — 候选池：扫描命中即入池，重复命中刷新（增量入池 + 存量刷新）
  watch      — 观察池：候选股连续观察 3-5 日，验证量能持续性与止损线
  watchlist  — 自选池：手动加入，输出四类提醒（调整/加仓/减仓/见顶清仓）

提醒逻辑基于最新 analyze() 指标：
  调整提醒   缩量回调（量比<0.8）但仍在 MA20 上方 —— 正常洗盘，继续持有观察
  加仓提醒   站上MA5、MA5上行、量比>1.2、RSI<75 —— 趋势延续
  减仓提醒   跌破MA5且MA5走平/下行，或量比<0.7且当日收阴 —— 动能衰减
  见顶清仓   放量跌破MA10（量比>1.5）、MACD死叉、或MA20乖离>25% —— 风险退出
"""
import json
import os
import time
from datetime import datetime

from . import datasource
from . import strategy as st
from . import patterns as pt

DEFAULT_PATH = os.path.expanduser("~/.main_wave/pools.json")


# ---------- 持久化 ----------

def load(path=DEFAULT_PATH):
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"candidates": [], "watch": [], "watchlist": [], "updated_at": None}


def save(pool, path=DEFAULT_PATH):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    pool["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(pool, f, ensure_ascii=False, indent=1)


# ---------- 扫描后更新（增量入池 + 存量刷新）----------

def update_after_scan(result, pool=None, path=DEFAULT_PATH, log=print):
    """把扫描命中结果合并进候选池与观察池。

    result: run_scan 输出 {industry, concept, stocks, ...}
    增量：池中不存在的 code → 新增（候选池 + 观察池）
    存量：已存在的 code → 刷新 score / last_seen / 指标
    返回 (新增数, 刷新数)
    """
    pool = pool or load(path)
    today = datetime.now().strftime("%Y-%m-%d")
    cand = {c["code"]: c for c in pool["candidates"]}
    wat = {w["code"]: w for w in pool["watch"]}
    n_new = n_upd = 0

    # 三模式都要入池：早期只遍历 stocks(A)，导致模式B/C命中结果全部丢失
    groups = (("A", result.get("stocks", [])),
              ("B", result.get("stocks_b", [])),
              ("C", result.get("stocks_c", [])))
    for pattern_key, lst in groups:
        for code, name, a in lst:
            if pattern_key == "A":
                score = st.score_of(a, result.get("_cfg"),
                                    result["meta"].get("mode", st.MODE_MAIN_WAVE))
                entry_price = a["close"]
                stop_line = round(a["ma20"] * 0.95, 2)
            else:
                score = float(a.get("score", 0))
                entry_price = float(a.get("close", 0))
                # 采用各模式自带止损线：B=fib*0.96 / C=ma10*0.97，
                # 早期统一用 ma20*0.95 对踩MA10入场的C股止损过宽
                stop_line = float(a.get("stop_line", 0))
            if code in cand:
                cand[code].update(last_seen=today, score=score, pattern=pattern_key)
                n_upd += 1
            else:
                cand[code] = dict(code=code, name=name, pattern=pattern_key, score=score,
                                  first_seen=today, last_seen=today)
                n_new += 1
            if code not in wat:
                wat[code] = dict(code=code, name=name, pattern=pattern_key,
                                 entry_date=today, entry_price=entry_price,
                                 stop_line=stop_line,
                                 days=0, history=[], status="监测中")
                log(f"  [观察池+] {name}({code}) [{pattern_key}]")

    pool["candidates"] = list(cand.values())
    pool["watch"] = list(wat.values())
    save(pool, path)
    return n_new, n_upd


def refresh_watch(pool=None, path=DEFAULT_PATH, log=print):
    """存量刷新观察池：拉取最新K线，更新观察天数/量能持续性/验证状态。

    验证标准（观察满3日判定）：
      通过：未收盘跌破 stop_line 且近3日量能未枯竭（均量比>0.8）
      失败：跌破 stop_line 或连续3日极度缩量滞涨
    """
    pool = pool or load(path)
    today = datetime.now().strftime("%Y-%m-%d")
    alerts = []
    for w in pool["watch"]:
        r = datasource.get_kline("hs", w["code"])
        if not r:
            continue
        _, recs = r
        a = st.analyze(recs)
        if a is None:
            continue
        if w["history"] and w["history"][-1]["date"] == recs[-1][0]:
            days = w["days"]  # 当日已刷新过
        else:
            days = w["days"] + 1
        vol_hist = [h.get("vol_ratio") for h in w["history"][-2:]] + [a["vol_ratio"]]
        avg_vol = sum(v for v in vol_hist if v) / max(len([v for v in vol_hist if v]), 1)
        broke = a["close"] < w.get("stop_line", 0)
        sustain = "放量延续" if a["vol_ratio"] >= 1.2 else ("平量" if avg_vol >= 0.8 else "缩量")
        if broke:
            status = "失败(破位)"
        elif days >= 3 and avg_vol < 0.8 and a["close"] < a["ma5"]:
            status = "失败(量枯)"
        elif days >= 3:
            status = "通过"
        else:
            status = "监测中"
        w.update(days=days, last_info=dict(
            close=a["close"], vol_ratio=a["vol_ratio"], chg=a["day_chg"]),
            history=(w["history"] + [dict(date=recs[-1][0], close=a["close"],
                                          vol_ratio=a["vol_ratio"])])[-10:],
            status=status, sustain=sustain)
        if status.startswith("失败"):
            alerts.append(f"❌ {w['name']}({w['code']}) 观察失败：{status}，剔除")
        elif status == "通过":
            alerts.append(f"✅ {w['name']}({w['code']}) 观察通过（{days}日），可考虑转入自选")
    save(pool, path)
    return alerts


# ---------- 自选池四类提醒 ----------

def watch_alerts(a):
    """基于最新指标计算四类提醒。返回 dict(adjust/add/reduce/top, advice)"""
    if a is None:
        return dict(adjust=False, add=False, reduce=False, top=False, advice="数据不足")
    vr, chg = a["vol_ratio"], a["day_chg"]
    adjust = vr < 0.8 and a["close"] > a["ma20"]
    add = a["close"] > a["ma5"] and a["slope5"] > 0 and vr > 1.2 and a.get("rsi", 50) < 75
    reduce = (a["close"] < a["ma5"] and a["slope5"] <= 0) or (vr < 0.7 and chg < 0)
    # 见顶：放量跌破MA10，或 MACD死叉且价格已跌破MA10（趋势破坏），
    # 或 MA20乖离>25% 且出现放量滞涨/跌破MA5（过热确认）。
    # 见顶需叠加确认条件，避免加速期强势龙头被误清仓
    overheating = a["dev20"] > 25 and (
        (vr > 1.5 and chg < 1.0) or a["close"] < a["ma5"])
    top = (vr > 1.5 and a["close"] < a["ma10"]) \
        or ("死叉" in a.get("macd", "") and a["close"] < a["ma10"]) \
        or overheating
    if top:
        advice = "⚠️ 见顶风险，建议清仓/大幅减仓"
    elif reduce:
        advice = "减仓观察，跌破关键位则退出"
    elif add:
        advice = "趋势延续，可加仓"
    elif adjust:
        advice = "缩量调整，持有观望"
    else:
        advice = "持有"
    return dict(adjust=adjust, add=add, reduce=reduce, top=top, advice=advice)


def refresh_watchlist(pool=None, path=DEFAULT_PATH, log=print):
    """刷新自选池提醒。返回 [(code, name, a, alerts)] 按风险排序"""
    pool = pool or load(path)
    out = []
    for w in pool["watchlist"]:
        r = datasource.get_kline("hs", w["code"])
        if not r:
            out.append((w["code"], w.get("name", ""), None, None))
            continue
        _, recs = r
        a = st.analyze(recs)
        q = datasource.tencent_quotes([w["code"]]).get(w["code"], {})
        if a and q.get("float_cap"):
            a["float_cap"] = q["float_cap"]
        out.append((w["code"], w.get("name", ""), a, watch_alerts(a)))
    order = {"top": 0, "reduce": 1, "add": 2, "adjust": 3}
    out.sort(key=lambda x: order.get(
        next((k for k in ("top", "reduce", "add", "adjust")
              if x[3] and x[3].get(k)), 4)))
    return out


def pool_add_watchlist(code, name="", pool=None, path=DEFAULT_PATH):
    pool = pool or load(path)
    if not any(w["code"] == code for w in pool["watchlist"]):
        pool["watchlist"].append(dict(code=code, name=name,
                                      added_date=datetime.now().strftime("%Y-%m-%d")))
        save(pool, path)
        return True
    return False


def pool_remove_watchlist(code, pool=None, path=DEFAULT_PATH):
    pool = pool or load(path)
    n = len(pool["watchlist"])
    pool["watchlist"] = [w for w in pool["watchlist"] if w["code"] != code]
    save(pool, path)
    return len(pool["watchlist"]) < n


# ---------- 单股三模式深度分析 ----------

def analyze_one(code, cfg=None):
    """输入个股代码，输出三模式判定 + 综合评分 + 四类提醒。
    返回 dict 或 None"""
    r = datasource.get_kline("hs", code)
    if not r:
        return None
    kname, recs = r
    q = datasource.tencent_quotes([code]).get(code, {})
    a = st.analyze(recs, float_cap=q.get("float_cap"))
    if a is None:
        return None
    a["chg_today"] = q.get("chg")

    out = dict(code=code, name=kname, a=a,
               alerts=watch_alerts(a),
               modes={"A": None, "B": None, "C": None})

    # 模式A（主升浪 + 沿5日线）
    out["modes"]["A"] = dict(
        score=st.score_of(a, cfg, st.MODE_MAIN_WAVE),
        hit=st.judge(a, cfg, st.MODE_MAIN_WAVE),
        ma5_score=st.score_of(a, cfg, st.MODE_MA5),
        ma5_hit=st.judge(a, cfg, st.MODE_MA5))

    # 模式B / 模式C
    for key, fn in (("B", pt.analyze_pattern_b), ("C", pt.analyze_pattern_c)):
        try:
            res = fn(recs, code=code, cfg=cfg)
        except Exception:
            res = None
        out["modes"][key] = (dict(res[0], score=res[1], hit=True) if res else None)
    return out
