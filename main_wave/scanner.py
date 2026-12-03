# -*- coding: utf-8 -*-
"""全市场扫描模块：板块 + 个股"""
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import datasource
from . import strategy as st
from . import patterns as pt
from . import config as cfgmod
from . import market


def scan_targets(items, prefix, mode, cfg=None, chg_map=None, workers=10,
                 progress_every=0, log=print):
    """并发扫描一组标的（板块或个股），仅模式A判定。

    items: [(code, name), ...]
    返回入选列表 [(code, name, 指标dict), ...]，按强度分降序。
    """
    res = []

    def worker(item):
        code, nm = item
        r = datasource.get_kline(prefix, code)
        if not r:
            return None
        kname, recs = r
        a = st.analyze(recs, float_cap=(chg_map or {}).get(code, {}).get("float_cap"))
        if a is None or not st.judge(a, cfg, mode):
            return None
        if chg_map is not None:
            a["chg_today"] = round(chg_map.get(code, {}).get("chg", 0.0), 2)
        return (code, nm or kname, a)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(worker, it) for it in items]
        done = 0
        for f in as_completed(futs):
            done += 1
            if progress_every and done % progress_every == 0:
                log(f"  [{prefix}] {done}/{len(items)}")
            r = f.result()
            if r:
                res.append(r)
    res.sort(key=lambda x: st.score_of(x[2], cfg, mode), reverse=True)
    return res


def scan_stocks_multi(items, cfg=None, quotes=None, workers=10,
                      progress_every=0, log=print, patterns="ABC"):
    """个股并发扫描：同时判定模式A/B/C。

    返回 dict(A=[(code,name,a)], B=[(code,name,info)], C=[(code,name,info)])
    模式A按评分排序；B/C按形态质量分排序。
    """
    quotes = quotes or {}
    out = {"A": [], "B": [], "C": []}

    def worker(item):
        code, nm = item
        r = datasource.get_kline("hs", code)
        if not r:
            return None
        kname, recs = r
        q = quotes.get(code, {})
        hit = []
        if "A" in patterns:
            a = st.analyze(recs, float_cap=q.get("float_cap"))
            if a is not None:
                a["chg_today"] = round(q.get("chg", 0.0), 2)
                if st.judge(a, cfg, st.MODE_MAIN_WAVE):
                    hit.append(("A", (code, nm or kname, a)))
        if "B" in patterns:
            try:
                res = pt.analyze_pattern_b(recs, code=code, cfg=cfg)
            except Exception:
                res = None
            if res:
                hit.append(("B", (code, nm or kname, res[0] | {"score": res[1]})))
        if "C" in patterns:
            try:
                res = pt.analyze_pattern_c(recs, code=code, cfg=cfg)
            except Exception:
                res = None
            if res:
                hit.append(("C", (code, nm or kname, res[0] | {"score": res[1]})))
        return hit

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(worker, it) for it in items]
        done = 0
        for f in as_completed(futs):
            done += 1
            if progress_every and done % progress_every == 0:
                log(f"  [个股] {done}/{len(items)}")
            for r in (f.result() or []):
                out[r[0]].append(r[1])
    for k in ("A", "B", "C"):
        key = (lambda x: st.score_of(x[2], cfg, st.MODE_MAIN_WAVE)) if k == "A" \
            else (lambda x: x[2].get("score", 0))
        out[k].sort(key=key, reverse=True)
    return out


def run_scan(mode=st.MODE_MAIN_WAVE, scope="all", stock_threshold=None,
             workers=10, regime="auto", overrides=None, log=print,
             patterns="ABC"):
    """执行扫描。

    mode: "main_wave" | "ma5"（模式A的评分口径）
    scope: "all" | "boards" | "stocks"
    stock_threshold: 个股初筛当日涨跌幅阈值%；None 时按行情自适应
    regime: "auto" | "strong" | "neutral" | "weak"
    overrides: 参数覆盖 dict（区间/权重/入选线）
    patterns: "A"/"B"/"C" 的组合，如 "ABC"（默认全扫）、"A"、"BC"
    返回 dict(industry, concept, stocks=A入选, stocks_b, stocks_c, meta)
    """
    # 大盘环境识别 → 选择区间与权重
    if regime == "auto":
        detected, rinfo = market.detect_regime(log=log)
    else:
        detected, rinfo = regime, {"source": "手动指定"}
    cfg = cfgmod.apply_overrides(cfgmod.get_config(detected), overrides)
    log(f"[策略配置] {cfg.describe().replace(chr(10), ' ')}")

    meta = {"mode": mode, "scope": scope, "patterns": patterns,
            "regime": detected, "regime_info": rinfo, "config": cfg.describe()}
    result = {"industry": [], "concept": [], "stocks": [],
              "stocks_b": [], "stocks_c": [], "meta": meta}

    if scope in ("all", "boards"):
        log("=== 行业板块扫描 ===")
        try:
            ind_items = datasource.get_industry_boards()
        except Exception as e:
            log(f"  行业列表获取失败: {e!r}")
            ind_items = []
        ind_up = scan_targets(ind_items, "bk", mode, cfg=cfg, workers=workers,
                              progress_every=40, log=log)
        meta["industry_total"] = len(ind_items)
        log(f"  行业板块入选: {len(ind_up)}/{len(ind_items)}")
        result["industry"] = ind_up

        log("=== 概念板块扫描 ===")
        try:
            gn_items = datasource.get_concept_boards()
        except Exception as e:
            log(f"  概念列表获取失败: {e!r}")
            gn_items = []
        gn_up = scan_targets(gn_items, "bk", mode, cfg=cfg, workers=workers,
                             progress_every=40, log=log)
        meta["concept_total"] = len(gn_items)
        log(f"  概念板块入选: {len(gn_up)}/{len(gn_items)}")
        result["concept"] = gn_up

    if scope in ("all", "stocks"):
        log("=== 个股扫描 ===")
        try:
            codes = datasource.get_all_a_codes()
        except Exception as e:
            log(f"  全A列表获取失败: {e!r}")
            codes = []
        log(f"  全A总数: {len(codes)}")

        quotes = datasource.tencent_quotes([c for c, _ in codes])
        log(f"  实时行情获取: {len(quotes)}")

        # 自适应初筛阈值：弱势市场抬高门槛、强势市场放宽；候选量过大时动态收紧
        th = stock_threshold
        if th is None:
            th = {"strong": 0.5, "neutral": 1.0, "weak": 1.5}.get(detected, 1.0)
            nA = sum(1 for c, _ in codes if quotes.get(c, {}).get("chg", -99) > th)
            if nA > 1400:
                th = max(th, 2.0)
            if nA > 2000:
                th = max(th, 3.0)

        chg_map = {c: quotes.get(c, {}) for c, _ in codes}
        if any(p in patterns for p in ("A", "B", "C")):
            # 模式A候选：当日涨跌幅 > th（趋势启动日）
            # 模式B候选：入场点是「放量突破日」(涨>4%)，必然在 A 候选集内（th≤3），
            #            入场日必为上涨日，不能用「当日下跌」初筛
            # 模式C候选：入场点是「急跌回踩日」，当日未必跌超5%（如2日累计跌12%但当日仅跌2%），
            #            放宽到 -3% 以覆盖温和回踩形态
            setA = {c for c, _ in codes if quotes.get(c, {}).get("chg", -99) > th}
            setC = {c for c, _ in codes if quotes.get(c, {}).get("chg", -99) < -3.0} \
                if "C" in patterns else set()
            cands = [(c, nm) for c, nm in codes if c in setA or c in setC]
            meta["stock_threshold"] = th
            log(f"  初筛: 模式A/B突破候选 {len(setA)} + 模式C急跌候选 {len(setC)} → 共 {len(cands)} 只")
            multi = scan_stocks_multi(cands, cfg=cfg, quotes=quotes,
                                      workers=workers, progress_every=200,
                                      log=log, patterns=patterns)
            result["stocks"] = multi.get("A", [])
            result["stocks_b"] = multi.get("B", [])
            result["stocks_c"] = multi.get("C", [])
            meta["stock_cands"] = len(cands)
            log(f"  模式A入选: {len(result['stocks'])}  模式B入选: {len(result['stocks_b'])}"
                f"  模式C入选: {len(result['stocks_c'])}")

    # 模式A连续放量倍数自适应：按本次命中数收紧/放松，下次扫描生效
    try:
        from . import adaptive
        hits = len(result.get("stocks", []))
        mult_used = adaptive.get_vol_mult()   # 本次扫描实际使用的倍数
        state = adaptive.adjust(hits)          # 按命中数调整，供下次扫描使用
        meta["vol_mult_used"] = mult_used
        meta["adaptive_hits"] = hits
        log(f"  [自适应] 模式A命中{hits}只(本次倍数{mult_used}) → 下次 {state['vol_mult']}")
    except Exception:
        pass

    meta["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    result["_cfg"] = cfg
    return result
