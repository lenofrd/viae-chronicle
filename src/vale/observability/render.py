"""中文渲染纯函数（任务 07）。

单条事件 → 一行可读摘要。任何异常 / 未知类型 / 缺字段都降级为可读占位，绝不抛出。
返回 RenderResult，带 degraded 标记，供统计「不静默失败」。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional

WEATHER_DESC = {
    "sunny": "晴",
    "cloudy": "多云",
    "light_rain": "小雨",
    "moderate_rain": "下雨",
    "heavy_rain": "大雨",
    "other": "天气变幻",
}

# 动作 → 中文动词（覆盖要求的 6 种；未知走兜底）
ACTION_VERB = {
    "eat": "进食",
    "rest": "歇息",
    "farm": "劳作",
    "collect_water": "打水",
    "harvest": "秋收",
    "borrow_grain": "借粮",
    "hunt": "打猎",
    "fish": "捕鱼",
    "weave": "织布",
}

# 作物/交易物品 → (量词, 存栏描述)。任务11：grain/vegetable 由田块 crop_type 决定。
ITEM_DESC = {
    "grain": ("石", "存粮"),
    "vegetable": ("担", "存菜"),
    "meat": ("斤", "肉存"),
    "fish": ("尾", "鱼存"),
    "cloth": ("匹", "布存"),
}


def _item_name(item: Optional[str]) -> str:
    return {"grain": "粮", "vegetable": "菜", "meat": "肉", "fish": "鱼", "cloth": "布"}.get(
        item or "", item or "?"
    )

# 采集类动作 → (动词, 产物名)。任务09：hunt 打猎产肉；任务10：fish 捕鱼产鱼。
# 新增采集生计只需在此加一行，gather_success/fail/injury 渲染自动复用，无需新增渲染函数。
GATHER_DESC = {
    "hunt": ("打猎", "肉"),
    "fish": ("捕鱼", "鱼"),
}


@dataclass
class RenderResult:
    text: str
    degraded: bool = False
    reason: Optional[str] = None  # 降级原因，便于 --debug / 摘要


def _num(v: Any, default: str = "?") -> str:
    if v is None:
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return f"{f:.0f}" if f.is_integer() else f"{f:.2f}"


def _render_weather(payload: dict) -> tuple[str, bool]:
    w = payload.get("weather")
    temp = payload.get("temperature_c")
    precip = payload.get("precipitation_mm")
    drought = payload.get("drought_state")
    parts = [f"天气{WEATHER_DESC.get(w, w or '未知')}"]
    if temp is not None:
        parts.append(f"气温{_num(temp)}度")
    if precip is not None and float(precip or 0) > 0:
        parts.append(f"降水{_num(precip)}mm")
    if drought not in (None, "none", "NONE"):
        parts.append(f"旱情{drought}")
    text = "，".join(parts)
    degraded = "weather" not in payload
    return text, degraded


def _render_season(payload: dict) -> tuple[str, bool]:
    frm = payload.get("from", "?")
    to = payload.get("to", "?")
    text = f"季节由 {frm} 入 {to}"
    degraded = "from" not in payload or "to" not in payload
    return text, degraded


def _render_action(payload: dict, names: Optional[dict[str, str]]) -> tuple[str, bool]:
    name = payload.get("agent_name", "?")
    action = payload.get("action")
    target = payload.get("target_node")
    tname = (names or {}).get(target, target) if target else None
    degraded = False

    verb = ACTION_VERB.get(action)
    if verb is None:
        # 未知 action 兜底
        return f"[{name}] 执行了未知动作「{action or '?'}」", True

    if action == "eat":
        eaten = next(
            (
                f for f in ("meat", "fish", "vegetable")
                if (payload.get(f + "_before") or 0) > (payload.get(f + "_after") or 0)
            ),
            None,
        )
        if eaten:
            body = f"吃了些{_item_name(eaten)}（{_item_name(eaten)}剩 {_num(payload.get(eaten + '_after'))}）"
        else:
            body = f"吃了些存粮（存粮剩 {_num(payload.get('grain_after'))} 石）"
    elif action == "rest":
        # 004：rest 就地回满，不再固定「在家」；闲时整段折算为一条休整事件
        mood = "闲时休整" if payload.get("idle") else "就地歇息"
        body = f"{mood}（体力 {_num(payload.get('stamina_after'))}）"
    elif action == "farm":
        growth = payload.get("field_growth_after")
        body = f"在{tname or '?'}劳作（长势 {_num(growth)}）"
    elif action == "collect_water":
        gain = _safe_diff(payload.get("water_after"), payload.get("water_before"))
        body = f"去{tname or '?'}打了水（缸中 {_num(payload.get('water_after'))}，+{gain}）"
    elif action == "harvest":
        crop = payload.get("crop") or "grain"
        unit, label = ITEM_DESC.get(crop, ("石", f"{crop}存"))
        gain = _safe_diff(payload.get(f"{crop}_after"), payload.get(f"{crop}_before"))
        after = payload.get(f"{crop}_after")
        repaid = _safe_diff(payload.get("debt_before"), payload.get("debt_after"))
        body = f"在{tname or '?'}秋收，打下 {gain} {unit}（{label}剩 {_num(after)}）"
        if repaid and repaid != "0":
            body += f"，还债 {repaid} 石"
    elif action == "borrow_grain":
        amount = _safe_diff(payload.get("grain_after"), payload.get("grain_before"))
        body = (f"去{tname or '?'}借了 {amount} 石粮"
                f"（存粮剩 {_num(payload.get('grain_after'))}，欠债 {_num(payload.get('debt_after'))}）")
    elif action == "hunt":
        body = f"去{tname or '?'}打猎（肉存 {_num(payload.get('meat_after'))}）"
    elif action == "fish":
        body = f"去{tname or '?'}捕鱼（鱼存 {_num(payload.get('fish_after'))}）"
    elif action == "weave":
        body = f"在{tname or '?'}织布（布存 {_num(payload.get('cloth_after'))} 匹）"
    else:  # 理论上不会到，兜底
        body = f"执行了 {action}"
        degraded = True

    if "agent_name" not in payload:
        degraded = True
    # 004：日内序号（旧库缺 slot 字段则不加前缀，按默认第 1 件降级显示）
    slot = payload.get("slot")
    prefix = f"当日第 {slot} 件：" if isinstance(slot, int) and slot >= 1 else ""
    return f"[{name}] {prefix}{body}", degraded


def _render_agent_error(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name", payload.get("agent_id", "?"))
    err = payload.get("error", "?")
    return f"[{name}] 处理出错：{err}", "error" not in payload


def _render_water_level(payload: dict) -> tuple[str, bool]:
    before = payload.get("before")
    after = payload.get("after")
    if before is None or after is None:
        return "水位变化（数据缺失）", True
    trend = "上升" if float(after) >= float(before) else "下降"
    return f"水位{trend}：{float(before) * 100:.1f}% → {float(after) * 100:.1f}%", False


_LOD_TIER_NAMES = {"fine": "精细", "normal": "常规", "coarse": "粗略"}


def _render_lod_tier_changed(payload: dict) -> tuple[str, bool]:
    subject = payload.get("subject")
    old = payload.get("old_tier")
    new = payload.get("new_tier")
    if not subject or not old or not new:
        return "细节档位变化（数据缺失）", True
    return (
        f"[{subject}] 细节档位 {_LOD_TIER_NAMES.get(str(old), old)}"
        f" → {_LOD_TIER_NAMES.get(str(new), new)}",
        False,
    )


_GEAR_NAMES = {"abundant": "充足", "low": "偏少", "scarce": "缺水", "dry": "断水"}


def _render_irrigation_gear(payload: dict) -> tuple[str, bool]:
    gear = payload.get("to")
    if not gear:
        return "灌溉条件变化（数据缺失）", True
    return f"灌溉条件转为「{_GEAR_NAMES.get(str(gear), gear)}」", False


def _render_water_consumed(payload: dict) -> tuple[str, bool]:
    amount = payload.get("amount")
    after = payload.get("after")
    if amount is None or after is None:
        return "家庭用水消耗（数据缺失）", True
    return f"家庭用水 {float(amount):g}（余 {float(after):g}）", False


def _render_water_source_initialized(payload: dict) -> tuple[str, bool]:
    node_id = payload.get("water_node")
    source = payload.get("source") or {}
    if not node_id or "current_stock" not in source or "capacity" not in source:
        return "水源库存初始化（数据缺失）", True
    return (
        f"水源[{node_id}]就绪：存量 {float(source['current_stock']):g}"
        f"/{float(source['capacity']):g}（再生 {float(source.get('regeneration_per_tick', 0)):g}/日，"
        f"日抽上限 {float(source.get('extraction_limit_per_tick', 0)):g}）",
        False,
    )


def _render_water_source_regenerated(payload: dict) -> tuple[str, bool]:
    node_id = payload.get("water_node")
    amount = payload.get("amount")
    after = payload.get("stock_after")
    if not node_id or amount is None or after is None:
        return "水源补水（数据缺失）", True
    return f"水源[{node_id}]补水 {float(amount):g}（存量 {float(after):g}）", False


def _render_water_withdrawn(payload: dict) -> tuple[str, bool]:
    node_id = payload.get("water_node")
    amount = payload.get("amount")
    after = payload.get("stock_after")
    who = payload.get("requester_id") or "?"
    if not node_id or amount is None or after is None:
        return "取水（数据缺失）", True
    return f"[{who}] 从水源[{node_id}]取水 {float(amount):g}（存量 {float(after):g}）", False


def _render_water_withdrawal_refused(payload: dict) -> tuple[str, bool]:
    node_id = payload.get("water_node")
    requested = payload.get("requested")
    granted = payload.get("granted")
    if not node_id or requested is None or granted is None:
        return "取水被拒（数据缺失）", True
    who = payload.get("requester_id") or "?"
    reason = payload.get("reason") or "?"
    return (
        f"[{who}] 从水源[{node_id}]取水被拒：请求 {float(requested):g}，"
        f"实给 {float(granted):g}（{reason}）",
        False,
    )


def _render_resource_harvest_refused(payload: dict) -> tuple[str, bool]:
    node = payload.get("resource_node")
    requested = payload.get("requested")
    granted = payload.get("granted")
    if not node or requested is None or granted is None:
        return "采集被拒（数据缺失）", True
    verb, _ = _gather_verb_product(payload.get("action", ""))
    who = payload.get("agent_id") or "?"
    reason = payload.get("reason") or "?"
    return (
        f"[{who}] 在[{node}]{verb}被拒：请求 {float(requested):g}，"
        f"实给 {float(granted):g}（{reason}）",
        False,
    )


def _safe_diff(after: Any, before: Any) -> str:
    try:
        return _num(float(after) - float(before))
    except (TypeError, ValueError):
        return "?"


def _render_debt_formed(payload: dict) -> tuple[str, bool]:
    debtor = payload.get("debtor_name") or payload.get("debtor_id") or "?"
    creditor = payload.get("creditor_name") or payload.get("creditor_id") or "?"
    amount = _num(payload.get("amount"))
    due = payload.get("due_tick")
    text = f"[{debtor}] 向 [{creditor}] 借粮 {amount} 石（到期 tick {due}）"
    degraded = not all(k in payload for k in ("creditor_id", "debtor_id", "amount", "due_tick"))
    return text, degraded


def _render_debt_collected(payload: dict) -> tuple[str, bool]:
    debtor = payload.get("debtor_name") or payload.get("debtor_id") or "?"
    creditor = payload.get("creditor_name") or payload.get("creditor_id") or "?"
    paid = _num(payload.get("amount_paid"))
    remaining = _num(payload.get("remaining"))
    if payload.get("overdue"):
        suffix = "（仍逾期）"
    else:
        try:
            suffix = "（已结清）" if float(payload.get("remaining", 0)) == 0 else ""
        except (TypeError, ValueError):
            suffix = ""
    text = f"[{creditor}] 向 [{debtor}] 催收，收回 {paid} 石（剩余 {remaining}）{suffix}"
    degraded = not all(k in payload for k in ("creditor_id", "debtor_id", "amount_paid"))
    return text, degraded


def _render_debt_defaulted(payload: dict) -> tuple[str, bool]:
    debtor = payload.get("debtor_name") or payload.get("debtor_id") or "?"
    creditor = payload.get("creditor_name") or payload.get("creditor_id") or "?"
    amount = _num(payload.get("amount"))
    overdue = payload.get("overdue_ticks")
    text = f"[{debtor}] 欠 [{creditor}] {amount} 石无力偿还，违约（逾期 {overdue} 天）"
    degraded = not all(k in payload for k in ("creditor_id", "debtor_id", "amount"))
    return text, degraded


def _render_debt_repaid(payload: dict) -> tuple[str, bool]:
    debtor = payload.get("debtor_name") or payload.get("debtor_id") or "?"
    creditor = payload.get("creditor_name") or payload.get("creditor_id") or "?"
    amount = _num(payload.get("amount"))
    remaining = _num(payload.get("remaining"))
    src = "（秋收）" if payload.get("source") == "harvest" else ""
    text = f"[{debtor}] 还 [{creditor}] {amount} 石{src}（剩余 {remaining}）"
    degraded = not all(k in payload for k in ("creditor_id", "debtor_id", "amount"))
    return text, degraded


def _render_health_recovered(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    before = _num(payload.get("before"))
    after = _num(payload.get("after"))
    text = f"[{name}] 健康回升 {before} → {after}"
    degraded = not all(k in payload for k in ("agent_id", "before", "after"))
    return text, degraded


def _gather_verb_product(action: str) -> tuple[str, str]:
    return GATHER_DESC.get(action, (action or "采集", "产物"))


def _render_gather_success(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    action = payload.get("action", "?")
    verb, product = _gather_verb_product(action)
    node = payload.get("resource_node", "?")
    amount = _num(payload.get("amount"))
    after = _num(payload.get("output_after"))
    text = f"[{name}] 去{node}{verb}，获得 {amount} {product}（{product}存 {after}）"
    degraded = not all(k in payload for k in ("agent_id", "action", "amount"))
    return text, degraded


def _render_gather_fail(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    action = payload.get("action", "?")
    verb, _ = _gather_verb_product(action)
    node = payload.get("resource_node", "?")
    reason = payload.get("reason", "未果")
    reason = {"unsuccessful_attempt": "未能采获", "stock_depleted": "存量耗尽",
              "below_transfer_unit": "不足最小交付量", "restricted": "禁止采集",
              "extraction_limit": "达到当日采集上限", "zero_request": "请求量为零"}.get(reason, reason)
    text = f"[{name}] 去{node}{verb}，{reason}"
    degraded = not all(k in payload for k in ("agent_id", "action"))
    return text, degraded


def _render_gather_injury(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    action = payload.get("action", "?")
    verb, _ = _gather_verb_product(action)
    loss = _num(payload.get("loss"))
    before = _num(payload.get("health_before"))
    after = _num(payload.get("health_after"))
    text = f"[{name}] {verb}时受伤，健康 {before} → {after}（损失 {loss}）"
    degraded = not all(k in payload for k in ("agent_id", "action", "loss"))
    return text, degraded


def _render_agent_incapacitated(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    health = _num(payload.get("health"))
    grace = payload.get("death_grace_ticks")
    suffix = f"（{grace} 天后若未恢复将死亡）" if grace is not None else ""
    text = f"[{name}] 健康触底（{health}），失能卧床，不再行动{suffix}"
    degraded = not all(k in payload for k in ("agent_id", "health"))
    return text, degraded


# 死因中文映射（任务12）；未知值原样展示且不降级（兼容旧事件 health_bottomed）
CAUSE_DESC = {
    "starvation": "饿死",
    "aging": "衰老",
    "injury": "伤重",
    "illness": "病故",
    "cold_exposure": "受寒",
    "health_bottomed": "健康耗尽",
}


def _render_agent_died(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    cause = payload.get("cause", "?")
    debt = _num(payload.get("outstanding_debt"))
    text = f"[{name}] 死亡（{CAUSE_DESC.get(cause, cause)}），遗留债务 {debt} 石"
    degraded = not all(k in payload for k in ("agent_id", "died_tick"))
    return text, degraded


def _render_agent_aged(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    age = _num(payload.get("age"))
    old_stage = payload.get("old_stage", "?")
    new_stage = payload.get("new_stage", "?")
    before = _num(payload.get("health_cap_before"))
    after = _num(payload.get("health_cap_after"))
    if payload.get("stage_changed"):
        text = f"[{name}] 年满 {age} 岁，入{new_stage}（健康上限 {before} → {after}）"
    else:
        text = f"[{name}] 年满 {age} 岁，仍在{new_stage}（健康上限 {before} → {after}）"
    if old_stage == "?":
        text = f"[{name}] 年满 {age} 岁（健康上限 {before} → {after}）"
    degraded = not all(k in payload for k in ("agent_id", "age", "health_cap_after"))
    return text, degraded


def _render_courtship_offer(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    target = payload.get("target_name") or payload.get("target_id") or "?"
    text = f"[{name}] 向 [{target}] 表达结亲意愿"
    degraded = not all(k in payload for k in ("agent_id", "target_id"))
    return text, degraded


def _render_agent_married(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    spouse = payload.get("spouse_name") or payload.get("spouse_id") or "?"
    dist = _num(payload.get("distance_tu"))
    text = f"[{name}] 与 [{spouse}] 结为夫妻（相距 {dist} TU）"
    degraded = not all(k in payload for k in ("agent_id", "spouse_id"))
    return text, degraded


def _render_agent_born(payload: dict) -> tuple[str, bool]:
    child = payload.get("child_name") or payload.get("agent_name") or payload.get("child_id") or "?"
    mother = payload.get("mother_name") or payload.get("mother_id") or "?"
    father = payload.get("father_name") or payload.get("father_id") or "?"
    pop = payload.get("population_after")
    suffix = f"，人口 {_num(pop)}" if pop is not None else ""
    text = f"[{child}] 出生（母 {mother}，父 {father}{suffix}）"
    degraded = not all(k in payload for k in ("child_id", "mother_id", "father_id"))
    return text, degraded


def _render_birth_asset_transfer(payload: dict) -> tuple[str, bool]:
    parent = payload.get("parent_name") or payload.get("parent_id") or "?"
    child = payload.get("child_name") or payload.get("child_id") or "?"
    items = payload.get("items") or {}
    parts = []
    if isinstance(items, dict):
        for item, qty in items.items():
            unit = ITEM_DESC.get(item, ("", ""))[0]
            parts.append(f"{_item_name(item)} {_num(qty)} {unit}".strip())
    text = f"[{parent}] 分给新生儿 [{child}] " + ("、".join(parts) if parts else "若干食物")
    degraded = not all(k in payload for k in ("parent_id", "child_id", "items"))
    return text, degraded


def _render_inheritance_executed(payload: dict) -> tuple[str, bool]:
    heir = payload.get("heir_name") or payload.get("heir_id") or "?"
    deceased = payload.get("deceased_name") or payload.get("deceased_id") or "?"
    item = payload.get("item")
    amount = _num(payload.get("amount"))
    unit = ITEM_DESC.get(item, ("", ""))[0]
    after = _num(payload.get("heir_after"))
    text = f"[{heir}] 继承 [{deceased}] 的{_item_name(item)} {amount} {unit}（继承后 {after}）".replace("  ", " ")
    degraded = not all(k in payload for k in ("heir_id", "deceased_id", "item", "amount"))
    return text, degraded


def _render_inheritance_escheated(payload: dict) -> tuple[str, bool]:
    deceased = payload.get("deceased_name") or payload.get("deceased_id") or "?"
    item = payload.get("item")
    amount = _num(payload.get("amount"))
    unit = ITEM_DESC.get(item, ("", ""))[0]
    text = f"[{deceased}] 的{_item_name(item)} {amount} {unit}无人继承，归公".replace("  ", " ")
    degraded = not all(k in payload for k in ("deceased_id", "item", "amount"))
    return text, degraded


def _render_debt_transferred(payload: dict) -> tuple[str, bool]:
    heir = payload.get("to_name") or payload.get("to_id") or "?"
    deceased = payload.get("from_name") or payload.get("from_id") or "?"
    creditor = payload.get("creditor_name") or payload.get("creditor_id") or "?"
    amount = _num(payload.get("amount"))
    text = f"[{heir}] 承继 [{deceased}] 欠 [{creditor}] 的债务 {amount} 石"
    degraded = not all(k in payload for k in ("from_id", "to_id", "creditor_id", "amount"))
    return text, degraded


def _render_household_member_transferred(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    source = payload.get("source_household_id") or "?"
    target = payload.get("target_household_id") or "?"
    text = f"[{name}] 从家庭 {source} 迁入家庭 {target}"
    degraded = not all(k in payload for k in ("agent_id", "source_household_id", "target_household_id"))
    return text, degraded


def _render_marriage_assets_transferred(payload: dict) -> tuple[str, bool]:
    transfer_type = payload.get("transfer_type")
    label = {"bride_price": "彩礼", "dowry": "陪嫁"}.get(transfer_type, "婚姻财物")
    source = payload.get("from_household_id") or "?"
    target = payload.get("to_household_id") or "?"
    names = {
        "grain": "粮", "coin": "铜钱", "vegetable": "蔬菜", "cloth": "布",
        "meat": "肉", "fish": "鱼", "water": "水", "firewood": "柴",
        "herbs": "药草", "hardwood": "硬木",
    }
    resources = payload.get("resources") or {}
    details = "、".join(
        f"{names.get(item, item)} {_num(amount)}"
        for item, amount in sorted(resources.items())
    ) or "无"
    text = f"{label}：家庭 {source} 向家庭 {target} 转移 {details}"
    degraded = not all(k in payload for k in ("transfer_type", "from_household_id", "to_household_id"))
    return text, degraded


def _render_household_merged(payload: dict) -> tuple[str, bool]:
    target = payload.get("target_household_id") or "?"
    source = payload.get("source_household_id") or "?"
    after_map = payload.get("target_assets_after") or {}
    after = after_map.get("grain") if isinstance(after_map, dict) else None
    members = len(payload.get("members_after") or [])
    text = f"家庭 {source} 并入 {target}（现有 {members} 人，存粮 {_num(after)} 石）"
    degraded = not all(k in payload for k in ("target_household_id", "source_household_id"))
    return text, degraded


def _render_household_split(payload: dict) -> tuple[str, bool]:
    source = payload.get("source_household_id") or "?"
    new_id = payload.get("new_household_id") or "?"
    head = payload.get("head_name") or payload.get("head_id") or "?"
    members = len(payload.get("members") or [])
    home = payload.get("home_node") or "?"
    text = f"家庭 {source} 分家：{head} 另立 {new_id}（{members} 人，住所 {home}）"
    degraded = not all(k in payload for k in ("source_household_id", "new_household_id"))
    return text, degraded


def _render_household_head_changed(payload: dict) -> tuple[str, bool]:
    household = payload.get("household_id") or "?"
    old_head = payload.get("old_head_name") or payload.get("old_head_id") or "?"
    new_head = payload.get("new_head_name") or payload.get("new_head_id") or "?"
    suffix = "（未成年户主）" if payload.get("head_is_minor") else ""
    text = f"家庭 {household} 户主由 [{old_head}] 变更为 [{new_head}]{suffix}"
    degraded = not all(k in payload for k in ("household_id", "new_head_id"))
    return text, degraded


def _render_household_dissolved(payload: dict) -> tuple[str, bool]:
    household = payload.get("household_id") or "?"
    last = payload.get("last_member_name") or payload.get("last_member_id") or "?"
    debts = payload.get("debts")
    if payload.get("reason") == "marriage_member_moved":
        text = f"家庭 {household} 因成员迁出而空置"
    else:
        text = f"家庭 {household} 因最后成员 [{last}] 死亡而消亡"
    if debts is not None:
        text += f"（遗留债务 {_num(debts)} 笔）"
    degraded = not all(k in payload for k in ("household_id", "last_member_id"))
    return text, degraded


def _render_household_work_nodes_changed(payload: dict) -> tuple[str, bool]:
    household = payload.get("household_id") or "?"
    before = payload.get("before") or []
    after = payload.get("after") or []
    workers = payload.get("work_capable_members")
    suffix = f"（可劳作 {_num(workers)} 人）" if workers is not None else ""
    text = (
        f"家庭 {household} 可分配田块由 {'/'.join(map(str, before)) or '无'} "
        f"调整为 {'/'.join(map(str, after)) or '无'}{suffix}"
    )
    degraded = not all(k in payload for k in ("household_id", "after"))
    return text, degraded


def _render_agent_work_node_changed(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    before = payload.get("before") or "无"
    after = payload.get("after") or "家庭分配"
    text = f"[{name}] 劳作点由 {before} 改为 {after}"
    if payload.get("reason") == "preference_invalid":
        text += "（原偏好失效）"
    degraded = not all(k in payload for k in ("agent_id", "reason"))
    return text, degraded


def _render_birth_skipped(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    household = payload.get("household_id") or "?"
    count = _num(payload.get("member_count"))
    cap = _num(payload.get("house_max_members"))
    text = f"家庭 {household} 已有 {count} 人达上限 {cap}，[{name}] 本次生育顺延"
    degraded = not all(k in payload for k in ("agent_id", "house_max_members"))
    return text, degraded


def _render_debt_written_off(payload: dict) -> tuple[str, bool]:
    creditor = payload.get("creditor_name") or payload.get("creditor_id") or "?"
    debtor = payload.get("debtor_name") or payload.get("debtor_id") or "?"
    amount = _num(payload.get("amount"))
    reason = payload.get("reason", "")
    text = f"[{debtor}] 欠 [{creditor}] 的 {amount} 石债务核销"
    if reason:
        text += f"（{reason}）"
    degraded = not all(k in payload for k in ("amount",))
    return text, degraded


def _render_debt_collection_attempt(payload: dict) -> tuple[str, bool]:
    debtor = payload.get("debtor_name") or payload.get("debtor_id") or "?"
    creditor = payload.get("creditor_name") or payload.get("creditor_id") or "?"
    amount = _num(payload.get("amount"))
    overdue = payload.get("overdue_ticks")
    text = f"[{creditor}] 向 [{debtor}] 催收 {amount} 石未果（已逾期 {overdue} 天）"
    degraded = not all(k in payload for k in ("creditor_id", "debtor_id", "amount"))
    return text, degraded


def _render_debt_forgiven(payload: dict) -> tuple[str, bool]:
    debtor = payload.get("debtor_name") or payload.get("debtor_id") or "?"
    creditor = payload.get("creditor_name") or payload.get("creditor_id") or "?"
    amount = _num(payload.get("amount"))
    cause = payload.get("cause", "?")
    text = f"[{creditor}] 核销 [{debtor}] 债务 {amount} 石（原因：{cause}）"
    degraded = not all(k in payload for k in ("creditor_id", "debtor_id", "amount"))
    return text, degraded


# -- 债务纠纷（任务15 阶段二：2 轮私下催收）-------------------------------- #
def _render_conflict_started(payload: dict) -> tuple[str, bool]:
    creditor = payload.get("creditor_name") or payload.get("creditor_id") or "?"
    debtor = payload.get("debtor_name") or payload.get("debtor_id") or "?"
    amount = _num(payload.get("amount"))
    overdue = payload.get("overdue_ticks")
    text = f"[{creditor}] 因 [{debtor}] 赊账逾期 {overdue} 天未还，私下上门讨债（欠 {amount} 石）"
    degraded = not all(
        k in payload for k in ("conflict_id", "creditor_id", "debtor_id", "amount")
    )
    return text, degraded


def _render_conflict_negotiation_round(
    payload: dict, names: Optional[dict[str, str]] = None,
) -> tuple[str, bool]:
    initiator = payload.get("initiator") or "?"
    # 任务17 补丁二：优先用 payload 自带姓名；旧库无该字段时回退 names 映射，再回退裸 id。
    creditor = payload.get("initiator_name") or (names or {}).get(initiator, initiator)
    round_no = payload.get("round")
    proposal = payload.get("proposal")
    amount = _num(payload.get("proposal_amount"))
    if round_no == 1:
        demand = {"full": "全额偿还", "partial": "先还一部分", "deferral": "宽限些时日"}.get(
            proposal, "还债"
        )
        # 任务17 裁决 4.1：读只读元数据体现记忆/前科影响；字段缺失或 null 回退现状文案。
        note = ""
        adjust = payload.get("social_adjustment")
        if adjust == "prior_broken→full":
            note = "（记得上次谈崩，这次张口就是全额）"
        elif adjust == "prior_repaid→deferral":
            note = "（念其上次守约，主动给了宽限）"
        elif payload.get("proposal_basis") == "prior_default":
            note = "（他有违约前科，一步不让）"
        elif payload.get("proposal_basis") == "kin":
            note = "（念在亲缘分上）"
        text = f"[{creditor}] 第 1 轮开口：{demand} {amount} 石{note}" if amount else (
            f"[{creditor}] 第 1 轮开口：{demand}{note}"
        )
    else:
        response = payload.get("response")
        reply = {
            "repay": "当场筹措还粮",
            "accept_deferral": "接受宽限",
            "request_deferral": "请求再延一期",
            "refuse": "一口回绝",
        }.get(response, "沉默")
        text = f"第 2 轮：债务人{reply}"
    degraded = not all(k in payload for k in ("conflict_id", "round"))
    return text, degraded


def _render_conflict_resolved(payload: dict) -> tuple[str, bool]:
    resolution = payload.get("resolution", "?")
    label = {"repaid": "已还清", "partial_repaid": "部分偿还", "deferred": "同意延期"}.get(
        resolution, resolution
    )
    if resolution == "deferred":
        text = f"[债务纠纷] 双方谈妥：延期至 tick {payload.get('new_due_tick', '?')}"
    else:
        text = f"[债务纠纷] 双方谈妥：{label}（本次还 {_num(payload.get('amount_paid'))} 石，余 {_num(payload.get('remaining'))}）"
    degraded = not all(k in payload for k in ("conflict_id", "resolution"))
    return text, degraded


def _render_conflict_broken(payload: dict) -> tuple[str, bool]:
    reason = payload.get("reason", "?")
    label = {"refused": "债务人拒不还债", "creditor_insists": "债主不肯再宽限"}.get(
        reason, reason
    )
    amount = _num(payload.get("amount"))
    text = f"[债务纠纷] 谈崩：{label}（欠 {amount} 石）"
    degraded = not all(k in payload for k in ("conflict_id", "reason"))
    return text, degraded


def _render_debt_deferred(payload: dict) -> tuple[str, bool]:
    debtor = payload.get("debtor_name") or payload.get("debtor_id") or "?"
    creditor = payload.get("creditor_name") or payload.get("creditor_id") or "?"
    amount = _num(payload.get("amount"))
    new_due = payload.get("new_due_tick")
    days = payload.get("deferral_days")
    text = f"[{debtor}] 欠 [{creditor}] 的 {amount} 石延期 {days} 天（新到期 tick {new_due}）"
    degraded = not all(
        k in payload for k in ("debtor_id", "creditor_id", "amount", "new_due_tick")
    )
    return text, degraded


_ACQ_LEVELS = {0: "陌生人", 1: "面熟", 2: "相识"}


def _render_acquaintance_changed(payload: dict) -> tuple[str, bool]:
    """任务16 阶段二：认知变化（交互升级 / 低频遗忘清理）。"""
    observer = payload.get("observer_name") or payload.get("observer_id") or "?"
    target = payload.get("target_name") or payload.get("target_id") or "?"
    old = _ACQ_LEVELS.get(payload.get("old_level"), str(payload.get("old_level")))
    new = _ACQ_LEVELS.get(payload.get("new_level"), str(payload.get("new_level")))
    cause = payload.get("cause")
    if cause == "forgot":
        text = f"[{observer}] 好些日子没打交道，已记不清 [{target}]（{old} → {new}）"
    else:
        text = f"[{observer}] 认下了 [{target}]（{old} → {new}）"
    degraded = not all(
        k in payload for k in ("observer_id", "target_id", "old_level", "new_level", "cause")
    )
    return text, degraded


_IMPRESSION_LABELS = {
    "defaulting": "屡次违约",
    "reliable": "向来守约",
    "unknown": "尚且说不准",
}


def _impression_label_text(label) -> str:
    return _IMPRESSION_LABELS.get(label, str(label))


def _render_impression_formed(payload: dict) -> tuple[str, bool]:
    """任务18 P1：印象首次形成。"""
    observer = payload.get("observer_name") or payload.get("observer_id") or "?"
    target = payload.get("target_name") or payload.get("target_id") or "?"
    label = _impression_label_text(payload.get("label"))
    text = f"[{observer}] 对 [{target}] 的印象：{label}"
    degraded = not all(
        k in payload for k in ("observer_id", "target_id", "label")
    )
    return text, degraded


def _render_impression_changed(payload: dict) -> tuple[str, bool]:
    """任务18 P1：印象翻转。"""
    observer = payload.get("observer_name") or payload.get("observer_id") or "?"
    target = payload.get("target_name") or payload.get("target_id") or "?"
    old = _impression_label_text(payload.get("old_label"))
    new = _impression_label_text(payload.get("label"))
    text = f"[{observer}] 对 [{target}] 的印象变了：{old} → {new}"
    degraded = not all(
        k in payload for k in ("observer_id", "target_id", "old_label", "label")
    )
    return text, degraded


def _render_trade_executed(payload: dict) -> tuple[str, bool]:
    buyer = payload.get("buyer_name") or payload.get("buyer_id") or "?"
    seller = payload.get("seller_name") or payload.get("seller_id") or "?"
    give = _item_name(payload.get("give_item"))
    take = _item_name(payload.get("take_item"))
    give_qty = _num(payload.get("give_qty"))
    take_qty = _num(payload.get("take_qty"))
    text = f"[{buyer}] 以 {take_qty} {take} 向 [{seller}] 换得 {give_qty} {give}（集市）"
    degraded = not all(
        k in payload for k in ("buyer_id", "seller_id", "give_item", "take_item", "give_qty", "take_qty")
    )
    return text, degraded


def _render_market_day_summary(payload: dict) -> tuple[str, bool]:
    count = _num(payload.get("participant_count"))
    trades = _num(payload.get("trade_count"))
    skipped = payload.get("skipped") or {}
    causes = []
    for key, label in (("too_far", "路远"), ("too_weak", "体力不足"), ("dead_or_incap", "亡故失能")):
        n = skipped.get(key, 0) if isinstance(skipped, dict) else 0
        if n:
            causes.append(f"{label} {_num(n)} 人")
    suffix = f"（{'，'.join(causes)}未至）" if causes else ""
    text = f"[集市] 集市日：{count} 人赴集，成交 {trades} 笔{suffix}"
    degraded = "participant_count" not in payload
    return text, degraded


def _render_weave_success(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    amount = _num(payload.get("amount"))
    after = _num(payload.get("cloth_after"))
    text = f"[{name}] 织成 {amount} 匹布（布存 {after} 匹）"
    degraded = not all(k in payload for k in ("agent_id", "amount"))
    return text, degraded


def _render_weave_fail(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    reason = payload.get("reason", "未成布")
    text = f"[{name}] 织布未成（{reason}）"
    degraded = not all(k in payload for k in ("agent_id", "reason"))
    return text, degraded


def _render_cold_exposure(payload: dict) -> tuple[str, bool]:
    name = payload.get("agent_name") or payload.get("agent_id") or "?"
    cloth = _num(payload.get("cloth"))
    before = _num(payload.get("health_before"))
    after = _num(payload.get("health_after"))
    text = f"[{name}] 家中只有 {cloth} 匹布，不足御寒，健康 {before} → {after}"
    degraded = not all(k in payload for k in ("agent_id", "health_before", "health_after"))
    return text, degraded


_VEGETATION_TYPE_NAMES = {
    "bare": "裸地",
    "herb": "草本",
    "shrub": "灌木",
    "conifer": "针叶林",
    "broadleaf": "阔叶林",
}
_DEGRADATION_NAMES = {
    "normal": "正常",
    "mild": "轻度退化",
    "severe": "重度退化",
    "exhausted": "耗尽",
}


def _render_vegetation_patch_initialized(payload: dict) -> tuple[str, bool]:
    patch_id = payload.get("patch_id")
    ctype = payload.get("community_type")
    biomass = payload.get("biomass")
    area_px = payload.get("area_px")
    if not patch_id or not ctype or biomass is None or area_px is None:
        return "植被斑块初始化（数据缺失）", True
    return (
        f"植被斑块[{patch_id}]就绪：{_VEGETATION_TYPE_NAMES.get(str(ctype), ctype)}，"
        f"生物量 {float(biomass):g} kg，{int(area_px)} 像元",
        False,
    )


def _render_vegetation_grown(payload: dict) -> tuple[str, bool]:
    patch_id = payload.get("patch_id")
    amount = payload.get("amount")
    after = payload.get("stock_after")
    if not patch_id or amount is None or after is None:
        return "植被生长（数据缺失）", True
    return f"植被[{patch_id}]生长 {float(amount):g} kg（存量 {float(after):g} kg）", False


def _render_vegetation_litter_fallen(payload: dict) -> tuple[str, bool]:
    patch_id = payload.get("patch_id")
    litter = payload.get("litter_amount")
    resp = payload.get("respiration_amount")
    after = payload.get("biomass_after")
    if not patch_id or litter is None or resp is None or after is None:
        return "植被枯落（数据缺失）", True
    return (
        f"植被[{patch_id}]枯落 {float(litter):g} kg、呼吸 {float(resp):g} kg"
        f"（存量 {float(after):g} kg）",
        False,
    )


def _render_vegetation_degradation(payload: dict, verb: str) -> tuple[str, bool]:
    patch_id = payload.get("patch_id")
    from_state = payload.get("from")
    to_state = payload.get("to")
    if not patch_id or not from_state or not to_state:
        return f"植被{verb}（数据缺失）", True
    return (
        f"植被[{patch_id}]{verb}：{_DEGRADATION_NAMES.get(str(from_state), from_state)}"
        f" → {_DEGRADATION_NAMES.get(str(to_state), to_state)}",
        False,
    )


def _render_vegetation_succession(payload: dict) -> tuple[str, bool]:
    patch_id = payload.get("patch_id")
    from_type = payload.get("from_type")
    to_type = payload.get("to_type")
    cause = payload.get("cause")
    if not patch_id or not from_type or not to_type:
        return "植被演替（数据缺失）", True
    reason = "持续积累" if cause == "sustained" else ("衰退" if cause == "decline" else cause)
    return (
        f"植被[{patch_id}]演替（{reason}）："
        f"{_VEGETATION_TYPE_NAMES.get(str(from_type), from_type)} → "
        f"{_VEGETATION_TYPE_NAMES.get(str(to_type), to_type)}",
        False,
    )


def _render_vegetation_colonized(payload: dict) -> tuple[str, bool]:
    source = payload.get("source_patch")
    target = payload.get("target_patch")
    amount = payload.get("amount")
    if not source or not target or amount is None:
        return "植被定殖（数据缺失）", True
    return f"植被[{source}]向[{target}]扩散定殖 {float(amount):g} kg", False


def _render_vegetation_foraged(payload: dict) -> tuple[str, bool]:
    patch_id = payload.get("patch_id")
    granted = payload.get("granted")
    after = payload.get("stock_after")
    sp = payload.get("species_id") or "?"
    if not patch_id or granted is None or after is None:
        return "植被被取食（数据缺失）", True
    return (
        f"植被[{patch_id}]被[{sp}]取食 {float(granted):g} kg"
        f"（存量 {float(after):g} kg）",
        False,
    )


def _render_wildlife_population_initialized(payload: dict) -> tuple[str, bool]:
    uid = payload.get("unit_id") or payload.get("patch_id") or "?"
    sp = payload.get("species_id") or "?"
    adults = payload.get("adults")
    if not uid or adults is None:
        return "鸟类种群初始化（数据缺失）", True
    return f"鸟类种群[{uid}]({sp})建立：成体 {int(adults)} 只", False


def _render_wildlife_born(payload: dict) -> tuple[str, bool]:
    sp = payload.get("species_id") or "?"
    n = payload.get("count")
    if n is None:
        return "鸟类繁殖（数据缺失）", True
    return f"鸟类[{sp}]繁殖 +{int(n)} 幼体", False


def _render_wildlife_died(payload: dict) -> tuple[str, bool]:
    sp = payload.get("species_id") or "?"
    cause = payload.get("cause") or "?"
    n = payload.get("count")
    if n is None:
        return "鸟类死亡（数据缺失）", True
    return f"鸟类[{sp}]死亡 {int(n)} 只（{cause}）", False


def _render_wildlife_fed(payload: dict) -> tuple[str, bool]:
    sp = payload.get("species_id") or "?"
    granted = payload.get("granted")
    after = payload.get("energy_after")
    if granted is None or after is None:
        return "鸟类摄食（数据缺失）", True
    return f"鸟类[{sp}]摄食 {float(granted):g} kg（能量 {float(after):.2f}）", False


def _render_wildlife_matured(payload: dict) -> tuple[str, bool]:
    sp = payload.get("species_id") or "?"
    n = payload.get("count")
    if n is None:
        return "鸟类成熟（数据缺失）", True
    return f"鸟类[{sp}]{int(n)} 只幼体成熟为成体", False


def _render_wildlife_predated(payload: dict) -> tuple[str, bool]:
    pred = payload.get("predator_species") or "?"
    prey = payload.get("prey_species") or "?"
    n = payload.get("count")
    if n is None:
        return "鸟类捕食（数据缺失）", True
    return f"[{pred}]捕食[{prey}] {int(n)} 只", False


def _render_wildlife_migrated(payload: dict) -> tuple[str, bool]:
    sp = payload.get("species_id") or "?"
    direction = payload.get("direction") or "?"
    season = payload.get("season") or "?"
    return f"鸟类[{sp}]{direction}迁（{season}）", False


def _render_wildlife_activity_changed(payload: dict) -> tuple[str, bool]:
    sp = payload.get("species_id") or "?"
    frm = payload.get("from") or "?"
    to = payload.get("to") or "?"
    return f"鸟类[{sp}]活动状态 {frm} → {to}", False


def _render_wildlife_diffused(payload: dict) -> tuple[str, bool]:
    sp = payload.get("species_id") or "?"
    src = payload.get("patch_id") or "?"
    to = payload.get("to_patch") or "?"
    n = payload.get("count")
    if n is None:
        return "鸟类扩散（数据缺失）", True
    return f"鸟类[{sp}]从[{src}]扩散到[{to}] {int(n)} 只", False


def _render_wildlife_consumed(payload: dict) -> tuple[str, bool]:
    sp = payload.get("species_id") or "?"
    after = payload.get("energy_after")
    if after is None:
        return "鸟类能量消耗（数据缺失）", True
    stress = "（饮水胁迫）" if payload.get("water_stress") else ""
    return f"鸟类[{sp}]消耗能量{stress}（余 {float(after):.2f}）", False


def render_event(evt: dict, names: Optional[dict[str, str]] = None) -> RenderResult:
    """渲染单条事件为一行中文摘要。永不抛出。"""
    if evt.get("_payload_broken"):
        return RenderResult(
            text=f"[#{evt.get('id','?')} tick={evt.get('tick','?')}] 载荷损坏（JSON 解析失败），原始片段见详情",
            degraded=True,
            reason="payload_broken_json",
        )
    event_type = evt.get("event_type")
    payload = evt.get("payload")
    if not isinstance(payload, dict):
        # 坏载荷：viewer 层已标 _payload_broken；这里给最小可读
        return RenderResult(
            text=f"[#{evt.get('id','?')} tick={evt.get('tick','?')}] 载荷损坏，无法渲染",
            degraded=True,
            reason="payload_not_dict",
        )

    try:
        if event_type == "weather_changed":
            text, degraded = _render_weather(payload)
            reason = "missing_weather_field" if degraded else None
        elif event_type == "season_changed":
            text, degraded = _render_season(payload)
            reason = "missing_season_field" if degraded else None
        elif event_type == "water_level_changed":
            text, degraded = _render_water_level(payload)
            reason = "missing_water_field" if degraded else None
        elif event_type == "lod_tier_changed":
            text, degraded = _render_lod_tier_changed(payload)
            reason = "missing_lod_field" if degraded else None
        elif event_type == "irrigation_gear_changed":
            text, degraded = _render_irrigation_gear(payload)
            reason = "missing_water_field" if degraded else None
        elif event_type == "water_consumed":
            text, degraded = _render_water_consumed(payload)
            reason = "missing_water_field" if degraded else None
        elif event_type == "water_source_initialized":
            text, degraded = _render_water_source_initialized(payload)
            reason = "missing_water_field" if degraded else None
        elif event_type == "water_source_regenerated":
            text, degraded = _render_water_source_regenerated(payload)
            reason = "missing_water_field" if degraded else None
        elif event_type == "water_withdrawn":
            text, degraded = _render_water_withdrawn(payload)
            reason = "missing_water_field" if degraded else None
        elif event_type == "water_withdrawal_refused":
            text, degraded = _render_water_withdrawal_refused(payload)
            reason = "missing_water_field" if degraded else None
        elif event_type == "resource_harvest_refused":
            text, degraded = _render_resource_harvest_refused(payload)
            reason = "missing_gather_field" if degraded else None
        elif event_type == "agent_action_taken":
            text, degraded = _render_action(payload, names)
            reason = "unknown_action_or_field" if degraded else None
        elif event_type == "agent_error":
            text, degraded = _render_agent_error(payload)
            reason = "missing_error_field" if degraded else None
        elif event_type == "debt_formed":
            text, degraded = _render_debt_formed(payload)
            reason = "missing_debt_field" if degraded else None
        elif event_type == "debt_collected":
            text, degraded = _render_debt_collected(payload)
            reason = "missing_debt_field" if degraded else None
        elif event_type == "debt_defaulted":
            text, degraded = _render_debt_defaulted(payload)
            reason = "missing_debt_field" if degraded else None
        elif event_type == "debt_repaid":
            text, degraded = _render_debt_repaid(payload)
            reason = "missing_debt_field" if degraded else None
        elif event_type == "health_recovered":
            text, degraded = _render_health_recovered(payload)
            reason = "missing_health_field" if degraded else None
        elif event_type == "gather_success":
            text, degraded = _render_gather_success(payload)
            reason = "missing_gather_field" if degraded else None
        elif event_type == "gather_fail":
            text, degraded = _render_gather_fail(payload)
            reason = "missing_gather_field" if degraded else None
        elif event_type == "gather_injury":
            text, degraded = _render_gather_injury(payload)
            reason = "missing_gather_field" if degraded else None
        elif event_type == "agent_incapacitated":
            text, degraded = _render_agent_incapacitated(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "agent_died":
            text, degraded = _render_agent_died(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "household_member_transferred":
            text, degraded = _render_household_member_transferred(payload)
            reason = "missing_household_field" if degraded else None
        elif event_type == "marriage_assets_transferred":
            text, degraded = _render_marriage_assets_transferred(payload)
            reason = "missing_household_field" if degraded else None
        elif event_type == "household_merged":
            text, degraded = _render_household_merged(payload)
            reason = "missing_household_field" if degraded else None
        elif event_type == "household_split":
            text, degraded = _render_household_split(payload)
            reason = "missing_household_field" if degraded else None
        elif event_type == "household_head_changed":
            text, degraded = _render_household_head_changed(payload)
            reason = "missing_household_field" if degraded else None
        elif event_type == "household_dissolved":
            text, degraded = _render_household_dissolved(payload)
            reason = "missing_household_field" if degraded else None
        elif event_type == "household_work_nodes_changed":
            text, degraded = _render_household_work_nodes_changed(payload)
            reason = "missing_household_field" if degraded else None
        elif event_type == "agent_work_node_changed":
            text, degraded = _render_agent_work_node_changed(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "birth_skipped":
            text, degraded = _render_birth_skipped(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "debt_written_off":
            text, degraded = _render_debt_written_off(payload)
            reason = "missing_debt_field" if degraded else None
        elif event_type == "debt_collection_attempt":
            text, degraded = _render_debt_collection_attempt(payload)
            reason = "missing_debt_field" if degraded else None
        elif event_type == "debt_forgiven":
            text, degraded = _render_debt_forgiven(payload)
            reason = "missing_debt_field" if degraded else None
        elif event_type == "debt_deferred":
            text, degraded = _render_debt_deferred(payload)
            reason = "missing_debt_field" if degraded else None
        elif event_type == "conflict_started":
            text, degraded = _render_conflict_started(payload)
            reason = "missing_conflict_field" if degraded else None
        elif event_type == "conflict_negotiation_round":
            text, degraded = _render_conflict_negotiation_round(payload, names)
            reason = "missing_conflict_field" if degraded else None
        elif event_type == "conflict_resolved":
            text, degraded = _render_conflict_resolved(payload)
            reason = "missing_conflict_field" if degraded else None
        elif event_type == "conflict_broken":
            text, degraded = _render_conflict_broken(payload)
            reason = "missing_conflict_field" if degraded else None
        elif event_type == "trade_executed":
            text, degraded = _render_trade_executed(payload)
            reason = "missing_trade_field" if degraded else None
        elif event_type == "market_day_summary":
            text, degraded = _render_market_day_summary(payload)
            reason = "missing_market_field" if degraded else None
        elif event_type == "weave_success":
            text, degraded = _render_weave_success(payload)
            reason = "missing_weave_field" if degraded else None
        elif event_type == "weave_fail":
            text, degraded = _render_weave_fail(payload)
            reason = "missing_weave_field" if degraded else None
        elif event_type == "cold_exposure":
            text, degraded = _render_cold_exposure(payload)
            reason = "missing_cold_field" if degraded else None
        elif event_type == "vegetation_patch_initialized":
            text, degraded = _render_vegetation_patch_initialized(payload)
            reason = "missing_vegetation_field" if degraded else None
        elif event_type == "vegetation_grown":
            text, degraded = _render_vegetation_grown(payload)
            reason = "missing_vegetation_field" if degraded else None
        elif event_type == "vegetation_litter_fallen":
            text, degraded = _render_vegetation_litter_fallen(payload)
            reason = "missing_vegetation_field" if degraded else None
        elif event_type == "vegetation_degraded":
            text, degraded = _render_vegetation_degradation(payload, "退化")
            reason = "missing_vegetation_field" if degraded else None
        elif event_type == "vegetation_recovered":
            text, degraded = _render_vegetation_degradation(payload, "恢复")
            reason = "missing_vegetation_field" if degraded else None
        elif event_type == "vegetation_succession":
            text, degraded = _render_vegetation_succession(payload)
            reason = "missing_vegetation_field" if degraded else None
        elif event_type == "vegetation_colonized":
            text, degraded = _render_vegetation_colonized(payload)
            reason = "missing_vegetation_field" if degraded else None
        elif event_type == "vegetation_foraged":
            text, degraded = _render_vegetation_foraged(payload)
            reason = "missing_vegetation_field" if degraded else None
        elif event_type == "wildlife_population_initialized":
            text, degraded = _render_wildlife_population_initialized(payload)
            reason = "missing_wildlife_field" if degraded else None
        elif event_type == "wildlife_born":
            text, degraded = _render_wildlife_born(payload)
            reason = "missing_wildlife_field" if degraded else None
        elif event_type == "wildlife_died":
            text, degraded = _render_wildlife_died(payload)
            reason = "missing_wildlife_field" if degraded else None
        elif event_type == "wildlife_fed":
            text, degraded = _render_wildlife_fed(payload)
            reason = "missing_wildlife_field" if degraded else None
        elif event_type == "wildlife_matured":
            text, degraded = _render_wildlife_matured(payload)
            reason = "missing_wildlife_field" if degraded else None
        elif event_type == "wildlife_predated":
            text, degraded = _render_wildlife_predated(payload)
            reason = "missing_wildlife_field" if degraded else None
        elif event_type == "wildlife_migrated":
            text, degraded = _render_wildlife_migrated(payload)
            reason = "missing_wildlife_field" if degraded else None
        elif event_type == "wildlife_activity_changed":
            text, degraded = _render_wildlife_activity_changed(payload)
            reason = "missing_wildlife_field" if degraded else None
        elif event_type == "wildlife_diffused":
            text, degraded = _render_wildlife_diffused(payload)
            reason = "missing_wildlife_field" if degraded else None
        elif event_type == "wildlife_consumed":
            text, degraded = _render_wildlife_consumed(payload)
            reason = "missing_wildlife_field" if degraded else None
        elif event_type == "agent_aged":
            text, degraded = _render_agent_aged(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "courtship_offer":
            text, degraded = _render_courtship_offer(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "agent_married":
            text, degraded = _render_agent_married(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "agent_born":
            text, degraded = _render_agent_born(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "birth_asset_transfer":
            text, degraded = _render_birth_asset_transfer(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "inheritance_executed":
            text, degraded = _render_inheritance_executed(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "inheritance_escheated":
            text, degraded = _render_inheritance_escheated(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "debt_transferred":
            text, degraded = _render_debt_transferred(payload)
            reason = "missing_life_field" if degraded else None
        elif event_type == "acquaintance_changed":
            text, degraded = _render_acquaintance_changed(payload)
            reason = "missing_social_field" if degraded else None
        elif event_type == "impression_formed":
            text, degraded = _render_impression_formed(payload)
            reason = "missing_social_field" if degraded else None
        elif event_type == "impression_changed":
            text, degraded = _render_impression_changed(payload)
            reason = "missing_social_field" if degraded else None
        else:
            # 未知事件类型兜底：展示原始载荷键（截断），不崩
            keys = ", ".join(list(payload.keys())[:8])
            text = f"[未知事件类型「{event_type}」] 载荷键：{keys}"
            return RenderResult(text=text, degraded=True, reason="unknown_event_type")

        return RenderResult(text=text, degraded=degraded, reason=reason)
    except Exception as exc:  # noqa: BLE001 — 渲染单条失败不得拖垮整体
        return RenderResult(
            text=f"[#{evt.get('id','?')}] 渲染失败：{type(exc).__name__}: {exc}",
            degraded=True,
            reason=f"render_exception:{type(exc).__name__}",
        )


def payload_preview(evt: dict, max_len: int = 800) -> str:
    """用于 show 子命令的完整 payload 展示，坏 JSON 时给原始片段。"""
    raw = evt.get("_raw_payload")
    if raw is not None:
        return raw[:max_len]
    payload = evt.get("payload")
    try:
        return json.dumps(payload, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        return str(payload)[:max_len]
