# -*- coding: utf-8 -*-
"""动态参数自适应：根据命中数量自动收紧/放松阈值

用户口径（模式A连续放量）：
  放量倍数在 [1.2, N] 之间浮动；
  若命中 > 200 只 → 调高倍数（收紧）；
  若命中 < 1 只  → 调低倍数（放松）。
用比例控制而非硬开关，避免命中数在边界反复横跳。
"""
import json
import os

STATE_PATH = os.path.expanduser("~/.main_wave/adaptive_state.json")
DEFAULT_MULT = 1.5       # 初始放量倍数
MIN_MULT = 1.2           # 下限（用户给定）
MAX_MULT = 4.0           # 上限 N
TARGET_HITS = 80         # 理想命中数（200 以下、1 以上的中间值）
STEP = 0.1               # 每次调整步长


def load():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"vol_mult": DEFAULT_MULT, "last_hits": None}


def save(state):
    os.makedirs(os.path.dirname(STATE_PATH) or ".", exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


def adjust(hits: int, state=None) -> dict:
    """根据本次命中数调整下次的放量倍数，返回更新后的 state。"""
    s = state or load()
    m = s.get("vol_mult", DEFAULT_MULT)
    if hits > 200:
        m = min(m + STEP * (1 + (hits - 200) // 100), MAX_MULT)
    elif hits < 1:
        m = max(m - STEP, MIN_MULT)
    elif 1 <= hits <= TARGET_HITS // 2:
        m = max(m - STEP * 0.5, MIN_MULT)   # 偏少，温和放松
    elif hits > TARGET_HITS * 1.5:
        m = min(m + STEP * 0.5, MAX_MULT)   # 偏多，温和收紧
    s.update(vol_mult=round(m, 2), last_hits=hits)
    save(s)
    return s


def get_vol_mult() -> float:
    return load().get("vol_mult", DEFAULT_MULT)
