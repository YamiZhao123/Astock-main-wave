# -*- coding: utf-8 -*-
"""
主升浪选股 CLI 入口（三模式 + 股池管理 + 自动提醒）

用法示例：
  # 三模式全市场扫描（A主升浪 B=斐波那契二浪 C=快速洗盘），自动更新股池
  python run_scan.py scan
  python run_scan.py scan --patterns A --scope boards
  python run_scan.py scan --regime weak --params '{"entry_score":68}'

  # 单股深度分析（三模式判定 + 综合评分 + 四类提醒）
  python run_scan.py analyze 600736

  # 观察池存量刷新 + 自选池提醒（输出纯文本，适合定时任务）
  python run_scan.py watch
  python run_scan.py watch --notify-only

  # 股池管理
  python run_scan.py pool --show watch
  python run_scan.py pool --add 600736 --name 苏州高新

  # 绩效台账（胜率 / 回撤 / 参数版本对比）
  python run_scan.py perf --backfill
  python run_scan.py perf --group params --window 10
  python run_scan.py pool --remove 600736

  # 冒烟测试 / 查看配置
  python run_scan.py --smoke
  python run_scan.py --show-config
"""
import os
import sys
import time
import json
import argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from main_wave import strategy as st
from main_wave import config as cfgmod
from main_wave.scanner import run_scan, scan_targets
from main_wave import report, signals, performance


def _load_params(value):
    if not value:
        return None
    if value.strip().startswith("{"):
        return json.loads(value)
    with open(value, encoding="utf-8") as f:
        return json.load(f)


def smoke_test():
    """小样本冒烟测试：知名个股三模式 + 2个行业板块"""
    print("[smoke] 开始冒烟测试 ...")
    font = report.setup_font()
    print(f"[smoke] 中文字体: {font}")

    from main_wave import market
    regime, info = market.detect_regime()
    cfg = cfgmod.get_config(regime)
    print(f"[smoke] 行情环境: {regime} → {cfg.name}")

    # 三模式单股分析
    for code in ("600736", "600519"):
        r = signals.analyze_one(code, cfg=cfg)
        if not r:
            print(f"[smoke] {code} 数据获取失败")
            continue
        a = r["a"]
        hits = [k for k, v in r["modes"].items() if v and v.get("hit")]
        print(f"[smoke] {r['name']}({code}): 评分A={r['modes']['A']['score']} "
              f"市值={a.get('float_cap')}亿 量比={a['vol_ratio']} 地量={a['ground']} "
              f"MACD={a['macd']} RSI={a['rsi']} 命中={hits or '无'} "
              f"提醒={r['alerts']['advice']}")

    boards = [("881101", None), ("881105", None)]
    res2 = scan_targets(boards, "bk", st.MODE_MA5, cfg=cfg, workers=2)
    print(f"[smoke] 板块沿5日线入选: {[x[1] for x in res2]}")
    print("[smoke] OK")
    return 0


def cmd_scan(args):
    overrides = _load_params(args.params)
    report.setup_font()
    result = run_scan(mode=args.mode, scope=args.scope,
                      stock_threshold=args.threshold, workers=args.workers,
                      regime=args.regime, overrides=overrides,
                      patterns=args.patterns.upper())

    out = args.out or f"主升浪扫描报告_{time.strftime('%Y%m%d_%H%M')}.html"
    path = report.render(result, out, cfg=result.get("_cfg"),
                         top_board=args.top_board, top_stock=args.top_stock)
    print(f"\n报告已生成: {os.path.abspath(path)}")

    # 股池更新（增量入池 + 存量刷新，仅个股范围）
    if args.scope in ("all", "stocks") and not args.no_pool:
        n_new, n_upd = signals.update_after_scan(result, log=print)
        print(f"股池更新: 新增 {n_new}，刷新 {n_upd}（观察池已同步）")

    # 绩效台账：信号落盘（不可变，参数快照随信号保存）
    if args.scope in ("all", "stocks"):
        performance.record_signals(result, log=print)

    print("SUMMARY", {"regime": result["meta"]["regime"],
                     "industry": len(result["industry"]),
                     "concept": len(result["concept"]),
                     "A": len(result["stocks"]),
                     "B": len(result.get("stocks_b", [])),
                     "C": len(result.get("stocks_c", []))})
    return 0


def cmd_analyze(args):
    cfg = cfgmod.get_config(args.regime if args.regime != "auto" else "neutral")
    r = signals.analyze_one(args.code.lstrip("shzs=").strip(), cfg=cfg)
    if not r:
        print(f"无法获取 {args.code} 的行情数据")
        return 1
    a = r["a"]
    print(f"\n=== {r['name']}({r['code']}) 深度分析 ===")
    print(f"现价 {a['close']}  当日 {a.get('chg_today', a['day_chg'])}%  "
          f"流通市值 {a.get('float_cap') or '-'}亿  量比 {a['vol_ratio']}")
    print(f"MA5 {a['ma5']}  MA10 {a['ma10']}  MA20 {a['ma20']}  "
          f"MA20乖离 {a['dev20']}%  RSI {a['rsi']}  MACD {a['macd']}")
    print(f"地量确认 {'是(%d日前)' % a['ground_days'] if a['ground'] else '否'}")

    print("\n-- 三模式判定 --")
    m = r["modes"]
    print(f"模式A 主升浪: 评分 {m['A']['score']}  "
          f"{'✅ 命中' if m['A']['hit'] else '未命中'}"
          f"（沿5日线 {'✅' if m['A']['ma5_hit'] else '✗'}，评分 {m['A']['ma5_score']}）")
    for k, label in (("B", "斐波那契二浪"), ("C", "快速洗盘")):
        info = m[k]
        if info:
            print(f"模式{k} {label}: ✅ 命中 评分 {info['score']}  "
                  + ", ".join(f"{kk}={vv}" for kk, vv in info.items()
                              if kk not in ("pattern", "close_series", "ma5_series",
                                            "ma10_series", "score", "hit")))
        else:
            print(f"模式{k} {label}: 未命中")

    al = r["alerts"]
    flags = [n for n, k in (("调整", "adjust"), ("加仓", "add"),
                            ("减仓", "reduce"), ("见顶清仓", "top")) if al[k]]
    print(f"\n-- 提醒 --  触发: {'、'.join(flags) or '无'}")
    print(f"综合建议: {al['advice']}")
    return 0


def cmd_watch(args):
    pool = signals.load()
    alerts = []

    print("=== 观察池存量刷新 ===")
    alerts += signals.refresh_watch(pool, log=print)
    for w in pool["watch"]:
        print(f"  {w['name']}({w['code']}) 第{w['days']}日 {w.get('sustain','')} "
              f"{w['status']} 现价{(w.get('last_info') or {}).get('close','-')}")

    print("\n=== 自选池四类提醒 ===")
    rows = signals.refresh_watchlist(pool, log=print)
    for code, name, a, al in rows:
        if a is None:
            print(f"  {name}({code}) 数据缺失")
            continue
        flags = [n for n, k in (("🟡调整", "adjust"), ("🟢加仓", "add"),
                                ("🟠减仓", "reduce"), ("🔴见顶", "top")) if al[k]]
        print(f"  {name}({code}) {a['close']} 量比{a['vol_ratio']} "
              f"{' '.join(flags) or '—'} → {al['advice']}")
        alerts.append(f"{name}({code}): {al['advice']}")

    if args.notify_only:
        print("\nNOTIFY-BEGIN")
        for line in alerts:
            print(line)
        print("NOTIFY-END")
    return 0


def cmd_pool(args):
    pool = signals.load()
    if args.add:
        code = args.add
        name = args.name or ""
        ok = signals.pool_add_watchlist(code, name)
        print(f"{'已加入' if ok else '已存在'}自选: {code} {name}")
    if args.remove:
        ok = signals.pool_remove_watchlist(args.remove)
        print(f"{'已移除' if ok else '不存在'}: {args.remove}")
    if args.clear_watch:
        pool["watch"] = []
        signals.save(pool)
        print("观察池已清空")

    for section in ([args.show] if args.show else ["candidates", "watch", "watchlist"]):
        items = pool.get(section, [])
        print(f"\n== {section} ({len(items)}) ==")
        for it in items[:args.limit]:
            if section == "watch":
                print(f"  {it['name']}({it['code']}) 入池{it['entry_date']} "
                      f"第{it['days']}日 {it['status']} 止损线{it.get('stop_line')}")
            else:
                print(f"  {it.get('name','')}({it['code']}) {it}")
    return 0


def cmd_perf(args):
    """绩效台账：回填 + 胜率/回撤统计。"""
    if args.import_pool:
        performance.import_from_pool(log=print)
    if args.backfill:
        performance.backfill(log=print, limit=args.limit)

    rows = performance._load()
    if args.json:
        print(json.dumps(dict(
            overview=performance.overview(rows, args.window),
            groups=performance.summarize(rows, args.window, args.group,
                                         args.metric),
            equity=performance.equity(rows, args.window),
        ), ensure_ascii=False, indent=1))
    else:
        print(performance.render_text(rows, args.window, args.group, args.metric))
        if args.html:
            path = performance.render_html(rows, args.window, args.group,
                                           args.html, args.metric)
            print(f"\n绩效报告已生成: {path}")
    return 0


def main():
    ap = argparse.ArgumentParser(
        description="主升浪选股：三模式扫描 + 股池管理 + 自动提醒")
    sub = ap.add_subparsers(dest="cmd")

    p_scan = sub.add_parser("scan", help="全市场扫描（默认三模式）")
    p_scan.add_argument("--patterns", default="ABC",
                        help="启用的模式组合，如 ABC / A / BC（默认ABC）")
    p_scan.add_argument("--mode", choices=[st.MODE_MAIN_WAVE, st.MODE_MA5],
                        default=st.MODE_MAIN_WAVE, help="模式A评分口径")
    p_scan.add_argument("--scope", choices=["all", "boards", "stocks"], default="all")
    p_scan.add_argument("--regime", choices=["auto", "strong", "neutral", "weak"],
                        default="auto")
    p_scan.add_argument("--params", default=None, help="参数覆盖 JSON")
    p_scan.add_argument("--threshold", type=float, default=None)
    p_scan.add_argument("--top-stock", type=int, default=60)
    p_scan.add_argument("--top-board", type=int, default=20)
    p_scan.add_argument("--workers", type=int, default=10)
    p_scan.add_argument("--out", default=None)
    p_scan.add_argument("--no-pool", action="store_true", help="不更新股池")

    p_an = sub.add_parser("analyze", help="单股三模式深度分析")
    p_an.add_argument("code", help="个股代码，如 600736 / sz000001")
    p_an.add_argument("--regime", choices=["auto", "strong", "neutral", "weak"],
                      default="auto")

    p_w = sub.add_parser("watch", help="观察池刷新 + 自选池提醒")
    p_w.add_argument("--notify-only", action="store_true",
                     help="仅输出提醒行（供定时任务/推送用）")

    p_p = sub.add_parser("pool", help="股池管理")
    p_p.add_argument("--show", choices=["candidates", "watch", "watchlist"])
    p_p.add_argument("--add", help="加入自选")
    p_p.add_argument("--name", default="", help="自选股名称")
    p_p.add_argument("--remove", help="移出自选")
    p_p.add_argument("--clear-watch", action="store_true", help="清空观察池")
    p_p.add_argument("--limit", type=int, default=50)

    p_perf = sub.add_parser("perf", help="绩效台账：胜率与回撤统计")
    p_perf.add_argument("--backfill", action="store_true", help="用日K回填未结算信号")
    p_perf.add_argument("--import-pool", action="store_true",
                        help="从现有观察池初始化信号日志")
    p_perf.add_argument("--window", type=int, default=5, choices=[3, 5, 10],
                        help="胜率统计窗口（默认5日）")
    p_perf.add_argument("--group", default="pattern",
                        choices=["pattern", "regime", "score", "params", "all"],
                        help="分组维度（默认按模式）")
    p_perf.add_argument("--limit", type=int, default=None,
                        help="本次最多回填多少条")
    p_perf.add_argument("--metric", default="auto",
                        choices=["auto", "ret", "float"],
                        help="统计指标：auto有成熟样本用窗口收益，否则用实时浮盈")
    p_perf.add_argument("--json", action="store_true", help="输出JSON")
    p_perf.add_argument("--html", default=None, help="生成HTML绩效报告")

    # 兼容旧的无子命令用法
    ap.add_argument("--mode", choices=[st.MODE_MAIN_WAVE, st.MODE_MA5],
                    help=argparse.SUPPRESS)
    ap.add_argument("--scope", choices=["all", "boards", "stocks"], help=argparse.SUPPRESS)
    ap.add_argument("--regime", choices=["auto", "strong", "neutral", "weak"],
                    help=argparse.SUPPRESS)
    ap.add_argument("--params", help=argparse.SUPPRESS)
    ap.add_argument("--threshold", type=float, help=argparse.SUPPRESS)
    ap.add_argument("--top-stock", type=int, help=argparse.SUPPRESS)
    ap.add_argument("--top-board", type=int, help=argparse.SUPPRESS)
    ap.add_argument("--workers", type=int, help=argparse.SUPPRESS)
    ap.add_argument("--out", help=argparse.SUPPRESS)
    ap.add_argument("--show-config", action="store_true")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--patterns", help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.smoke:
        return smoke_test()
    if args.show_config:
        regime = args.regime or "auto"
        if regime == "auto":
            from main_wave import market
            regime, _ = market.detect_regime()
        cfg = cfgmod.apply_overrides(cfgmod.get_config(regime), _load_params(args.params))
        print(cfg.describe())
        return 0

    if args.cmd == "scan":
        return cmd_scan(args)
    if args.cmd == "analyze":
        return cmd_analyze(args)
    if args.cmd == "watch":
        return cmd_watch(args)
    if args.cmd == "pool":
        return cmd_pool(args)
    if args.cmd == "perf":
        return cmd_perf(args)

    # 旧用法兼容：无子命令时按 scan 处理
    return cmd_scan(argparse.Namespace(
        patterns=getattr(args, "patterns", None) or "ABC",
        mode=args.mode or st.MODE_MAIN_WAVE, scope=args.scope or "all",
        regime=args.regime or "auto", params=args.params,
        threshold=args.threshold, top_stock=60, top_board=20,
        workers=10, out=args.out, no_pool=False))


if __name__ == "__main__":
    sys.exit(main())
