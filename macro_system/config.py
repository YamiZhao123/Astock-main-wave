# -*- coding: utf-8 -*-
"""宏观系统配置：权重、阈值、缓存（v4）

风险偏好分采用「一票否决 + 历史分位标准化 + 快慢分层」，不线性相加。
"""
import os
from pathlib import Path

CACHE_DIR = Path(os.path.expanduser("~")) / ".main_wave" / "macro_cache"
CACHE_TTL = {"macro": 86400, "market": 300, "flow": 300}  # 宏观按天、行情/资金按5分钟

# 标准化后各维度权重（用于基础分，不再是绝对值拍脑袋加权）
BASE_WEIGHTS = {
    "liquidity": 0.30,   # 美债利率/美元
    "rate_expect": 0.20, # 非农/CPI/失业率预期差
    "commodity": 0.20,   # 金银比/铜金比
    "global": 0.20,      # SOX/纳指联动
    "funding": 0.10,     # 北向/两融（暂无源，中性处理）
}

# 一票否决线（任一触发 → 直接防御，不参与加权）
VETO = {
    "vix_above": 30.0,        # VIX > 30
    "sox_drop_pct": -4.0,     # SOX 单日跌 > 4%
    "gold_surge_pct": 3.0,    # 纽约金单日涨 > 3%（避险急升）
    "usd_weekly_pct": 3.0,    # 美元指数周涨 > 3%
}

# 风险偏好分档
BULL_LINE = 70.0
BEAR_LINE = 40.0

# 支线修正分单日上限（事件总线/资金流，防止小作文打满分数）
MAX_ADJUST = 15.0

# 状态 → 仓位上限（机会权重 ≠ 仓位，防御时仍可找C类机会但压低仓位）
POSITION_CAP = {"进攻": 1.00, "中性": 0.60, "防御": 0.30}

# 状态 → 三模式权重与入选线（模式C反向配置）
MODE_PARAMS = {
    "进攻": {"weights": {"A": 1.2, "B": 0.8, "C": 0.8}, "entry_score": 55.0},
    "中性": {"weights": {"A": 1.0, "B": 1.0, "C": 1.0}, "entry_score": 62.0},
    "防御": {"weights": {"A": 0.8, "B": 1.2, "C": 1.3}, "entry_score": 66.0},
}

# 宏观→大盘相位判断（宏观领先、大盘滞后）
# (宏观方向, 大盘方向) -> (动作, 仓位系数)
PHASE_MATRIX = {
    ("转强", "弱"): ("底部布局窗口：小仓试错，只做B/C低吸", 0.3),
    ("强", "强"):   ("趋势确认：正常进攻", 1.0),
    ("转弱", "强"): ("顶部预警：减仓，仅做模式B", 0.3),
    ("弱", "弱"):   ("空仓观望", 0.0),
}

# 新浪 hf_ 商品代码
HF_SYMBOLS = {"gold": "hf_GC", "silver": "hf_SI", "oil": "hf_CL", "copper": "hf_CAD"}

# akshare 宏观接口（均含 今值/预测值/前值，可直接算预期差）
MacroSeries = {
    "nonfarm": "macro_usa_non_farm",
    "unemployment": "macro_usa_unemployment_rate",
    "cpi": "macro_usa_cpi_monthly",
    "fed_rate": "macro_bank_usa_interest_rate",
}
