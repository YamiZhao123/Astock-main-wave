# -*- coding: utf-8 -*-
"""
区间化参数配置

设计原则：
  - 所有阈值用「区间」(low, ideal, high) 表达，而非单一硬阈值
  - 不同大盘环境（强势/震荡/弱势）使用不同的区间和权重
  - 评分制代替全有全无的布尔判定，温和放宽/收紧
"""
from dataclasses import dataclass, field
from typing import Dict, Tuple

Band = Tuple[float, float, float]  # (下限, 理想值, 上限)


def band_score(v: float, band: Band, reverse: bool = False) -> float:
    """区间得分 0~1。

    常规：低于下限=0，下限→理想值线性升至1，理想值→上限缓慢衰减至0.5，超过上限=0.3
    reverse=True：数值越小越好（用于乖离率等风险指标）
    """
    low, ideal, high = band
    if reverse:
        if v <= low:
            return 1.0
        if v >= high:
            return 0.0
        if v <= ideal:
            return 1.0 - 0.3 * (v - low) / max(ideal - low, 1e-9)
        return 0.7 * (1.0 - (v - ideal) / max(high - ideal, 1e-9))
    if v <= low:
        return 0.0
    if v >= high:
        return 0.3
    if v <= ideal:
        return (v - low) / max(ideal - low, 1e-9)
    return 1.0 - 0.5 * (v - ideal) / max(high - ideal, 1e-9)


@dataclass
class StrategyConfig:
    """策略配置：区间 + 权重 + 入选线"""
    name: str = "default"
    slopes: Band = (0.0, 1.5, 5.0)          # MA5/MA20斜率(%)
    vol: Band = (0.9, 1.4, 3.0)             # 量比
    near_high: Band = (96.0, 99.0, 100.0)   # 距20日新高(%)
    dev5: Band = (0.0, 2.5, 7.0)            # MA5乖离(%)
    dev20: Band = (3.0, 8.0, 25.0)          # MA20乖离(%)，越小越好
    weights: Dict[str, float] = field(default_factory=lambda: dict(
        trend=20, momentum=20, breakout=15, volume=25, safety=20))
    entry_score: float = 62.0               # 入选分
    require_above_ma20: bool = True          # 底线：收盘必须站上MA20

    def describe(self) -> str:
        w = ", ".join(f"{k}={v}" for k, v in self.weights.items())
        return (f"{self.name} | 入选线={self.entry_score} | 权重: {w}\n"
                f"  斜率区间={self.slopes} 量比={self.vol} 新高={self.near_high}\n"
                f"  MA5乖离={self.dev5} MA20乖离(越小越好)={self.dev20}")


# 大盘环境 → 配置
PRESETS: Dict[str, StrategyConfig] = {
    "strong": StrategyConfig(
        name="强势市场",
        slopes=(0.0, 2.0, 6.0),
        vol=(0.8, 1.3, 3.0),
        near_high=(95.0, 99.0, 100.0),
        dev5=(0.0, 3.0, 10.0),
        dev20=(5.0, 12.0, 35.0),
        weights=dict(trend=25, momentum=25, breakout=20, volume=15, safety=15),
        entry_score=55.0,
    ),
    "neutral": StrategyConfig(
        name="震荡市场",
        slopes=(0.0, 1.5, 4.0),
        vol=(0.9, 1.4, 3.0),
        near_high=(96.0, 99.0, 100.0),
        dev5=(0.0, 2.5, 7.0),
        dev20=(3.0, 8.0, 25.0),
        weights=dict(trend=20, momentum=20, breakout=15, volume=25, safety=20),
        entry_score=62.0,
    ),
    "weak": StrategyConfig(
        name="弱势市场",
        slopes=(0.2, 1.2, 3.0),
        vol=(1.0, 1.6, 3.5),
        near_high=(97.0, 99.5, 100.0),
        dev5=(0.3, 2.0, 5.0),
        dev20=(2.0, 5.0, 15.0),
        weights=dict(trend=15, momentum=10, breakout=10, volume=30, safety=35),
        entry_score=70.0,
    ),
}


def get_config(regime: str) -> StrategyConfig:
    return PRESETS.get(regime, PRESETS["neutral"])


# ---------- 市值-量能联动 ----------
# 流通市值（亿元）分段 → 量比区间。小市值弹性大但易被操纵，要求更高放量确认；
# 大市值放量稀缺、可信度高，量比要求降低但量能权重提升。
CAP_VOL_BANDS = [
    (30,   (1.0, 1.8, 4.0),  +0),   # <30亿：小盘，量比≥1.8才算真启动
    (100,  (0.95, 1.5, 3.5), +0),   # 30-100亿
    (300,  (0.9, 1.3, 3.0),  +5),   # 100-300亿：放量可信，量能权重+
    (None, (0.8, 1.2, 2.5),  +10),  # >300亿：大盘放量极稀缺，权重++
]


def cap_tier(float_cap: float):
    """流通市值 → (量比区间, 量能权重加成)。float_cap 为 None 时按中档处理"""
    if float_cap is None or float_cap <= 0:
        return CAP_VOL_BANDS[1][1], 0
    for upper, band, wbonus in CAP_VOL_BANDS:
        if upper is not None and float_cap <= upper:
            return band, wbonus
    return CAP_VOL_BANDS[-1][1], CAP_VOL_BANDS[-1][2]


def apply_overrides(cfg: StrategyConfig, overrides: dict) -> StrategyConfig:
    """用命令行/配置文件覆盖部分参数（不修改全局预设）"""
    import copy
    c = copy.deepcopy(cfg)
    for k, v in (overrides or {}).items():
        if k in ("slopes", "vol", "near_high", "dev5", "dev20"):
            if isinstance(v, (list, tuple)) and len(v) == 3:
                setattr(c, k, tuple(float(x) for x in v))
        elif k == "weights" and isinstance(v, dict):
            c.weights.update({a: float(b) for a, b in v.items()})
        elif k == "entry_score":
            c.entry_score = float(v)
        elif k == "require_above_ma20":
            c.require_above_ma20 = bool(v)
        elif k == "name":
            c.name = str(v)
    return c
