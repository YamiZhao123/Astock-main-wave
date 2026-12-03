# -*- coding: utf-8 -*-
"""消息事件总线：把消息变成带方向/强度/半径/半衰期/可信度的修正项

设计要点：
  - 消息不替代趋势分，只作为「修正项」且有单日上限（config.MAX_ADJUST）
  - 长期政策与短线小作文分级处理，半衰期不同（decay_rate）
  - 证伪直接归零并置负分，不是继续衰减
  - 小作文只能进观察池，不改变主趋势
"""
from datetime import datetime, timedelta

# 消息分级 → (半衰期天数, 可信度基线, 是否可改主趋势)
LEVELS = {
    "S": dict(half_life=180, credibility="官方", can_shift_trend=True),   # 长期政策/制度
    "A": dict(half_life=7,   credibility="公告", can_shift_trend=True),   # 产业事件
    "B": dict(half_life=1.5, credibility="传闻", can_shift_trend=False),  # 小作文
    "C": dict(half_life=0,   credibility="公告", can_shift_trend=True),   # 突发（即时预警）
}

_RADIUS_W = {"大盘": 1.0, "板块": 0.6, "个股": 0.3}


class EventBus:
    def __init__(self):
        self.events = []

    def add(self, level="B", direction=1, strength=3, radius="板块",
            target="", note="", occurred=None):
        """登记一条消息事件。direction: 1利多 / -1利空 / 0中性"""
        spec = LEVELS.get(level, LEVELS["B"])
        self.events.append({
            "level": level, "direction": direction, "strength": strength,
            "radius": radius, "target": target, "note": note,
            "occurred": occurred or datetime.now().strftime("%Y-%m-%d"),
            "half_life": spec["half_life"], "credibility": spec["credibility"],
            "can_shift_trend": spec["can_shift_trend"],
            "invalidated": False,
        })
        return self.events[-1]

    def invalidate(self, index):
        """证伪：直接归零并转为负分（辟谣的杀伤力大于衰减）"""
        if 0 <= index < len(self.events):
            e = self.events[index]
            e["invalidated"] = True
            e["direction"] = -abs(e["direction"])
        return self

    def adjustment(self, on_date=None):
        """计算当日修正分：Σ 方向×强度×半径权重×时间衰减。
        证伪事件给固定负分；小作文权重折半（低可信度）。
        """
        today = datetime.strptime(on_date or datetime.now().strftime("%Y-%m-%d"), "%Y-%m-%d")
        total = 0.0
        for e in self.events:
            if e["invalidated"]:
                total -= e["strength"] * 1.5
                continue
            occurred = datetime.strptime(e["occurred"], "%Y-%m-%d")
            t = max((today - occurred).days, 0)
            decay = 0.5 ** (t / max(e["half_life"], 0.5))
            w = _RADIUS_W.get(e["radius"], 0.3)
            if e["level"] == "B":
                w *= 0.5  # 传闻低可信度，影响减半
            total += e["direction"] * e["strength"] * w * decay
        return round(total, 2)

    def alerts(self):
        """突变预警：C级突发 + 证伪 + 高强度小作文，直通推送不等趋势信号"""
        out = []
        for e in self.events:
            if e["level"] == "C":
                out.append(f"🚨 突发：{e['note']} ({e['target']})")
            elif e["invalidated"]:
                out.append(f"❌ 证伪：{e['note']} — 已置负分")
            elif e["level"] == "B" and e["strength"] >= 4:
                out.append(f"⚠️ 高强度传闻：{e['note']} — 仅观察池，需证伪")
        return out

    def active_for(self, target=None, radius=None):
        """取作用于特定对象/半径的事件（供板块映射与个股过滤使用）"""
        return [e for e in self.events if not e["invalidated"]
                and (target is None or e["target"] == target)
                and (radius is None or e["radius"] == radius)]
