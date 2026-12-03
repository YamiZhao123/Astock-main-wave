# -*- coding: utf-8 -*-
"""轻量文件缓存（替代 Redis：沙箱无 Redis 且过重）"""
import json
import time
from ..config import CACHE_DIR


def get(key: str, ttl: int):
    p = CACHE_DIR / f"{key}.json"
    if not p.exists():
        return None
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if time.time() - d.get("ts", 0) < ttl:
            return d.get("data")
    except Exception:
        pass
    return None


def put(key: str, data):
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with open(CACHE_DIR / f"{key}.json", "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "data": data}, f, ensure_ascii=False, default=str)
    except Exception:
        pass  # 缓存失败不影响主流程
