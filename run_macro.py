# -*- coding: utf-8 -*-
"""宏观仪表盘 CLI（P1）

用法：
  python run_macro.py              # 打印风险偏好分仪表盘
  python run_macro.py --json       # JSON 输出（供定时任务/其他模块调用）
  python run_macro.py --demo-event # 附事件总线演示
"""
import argparse
import json

from macro_system.data import fetcher
from macro_system.signals.macro_score import compute
from macro_system.signals.event_bus import EventBus
from macro_system.config import POSITION_CAP, MODE_PARAMS


def fmt(data):
    s = data["score"]
    lines = [
        "=" * 56,
        f"  宏观仪表盘  |  风险偏好分 {s:>5.1f}/100  [{data['state']}]",
        "=" * 56,
        f"  一票否决: {', '.join(data['veto']) if data['veto'] else '无'}",
        f"  主干基础分 {data['base']:.1f}  +  支线修正 {data['adjustment']:+.1f}  =  {s:.1f}",
        f"  宏观方向: {data['direction']} (较上次 {data['delta']:+.1f})",
        "",
        "  ── 维度得分 ──",
    ]
    for k, label in (("liquidity", "流动性  "), ("rate_expect", "降息预期"),
                     ("commodity", "商品    "), ("global", "全球联动"), ("funding", "资金面  ")):
        lines.append(f"    {label}  {data['dimensions'][k]:>5.1f}")
    lines += ["", "  ── 数据依据 ──"]
    for k, v in data["hints"].items():
        lines.append(f"    {k:<6} {v}")
    lines += [
        "",
        "  ── 决策参数 ──",
        f"    仓位上限 {data['position_cap'] * 100:.0f}%  |  "
        f"模式权重 A/M/C = {data['mode_params']['weights']['A']}/"
        f"{data['mode_params']['weights']['B']}/{data['mode_params']['weights']['C']}  |  "
        f"入选线 {data['mode_params']['entry_score']}",
        "=" * 56,
    ]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--adjust", type=float, default=0.0,
                    help="支线修正分（事件总线/资金流提供，默认0）")
    ap.add_argument("--demo-event", action="store_true", help="演示事件总线")
    args = ap.parse_args()

    data = fetcher.fetch_all()
    result = compute(data, adjustment=args.adjust)

    if args.demo_event:
        bus = EventBus()
        bus.add("S", 1, 4, "板块", "算力", "人工智能+写入国家规划")
        bus.add("B", 1, 5, "个股", "某CPO", "获大厂订单传闻")
        bus.invalidate(1)
        result["event_adjust"] = bus.adjustment()
        result["event_alerts"] = bus.alerts()

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(fmt(result))
        if args.demo_event:
            print(f"\n  事件总线修正 {result['event_adjust']:+.2f}")
            for a in result["event_alerts"]:
                print(f"  {a}")


if __name__ == "__main__":
    main()
