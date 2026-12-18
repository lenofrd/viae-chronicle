"""植被动态模块（E3，02-ecology-profile-and-vegetation.md §3；Environment 侧）。

机制（每 tick 每斑块，全确定性、零随机，§3.6）：

1. 生长：``growth = base_growth_per_day × climate × water × soil × stress × 承载余量``
   （承载封顶后趋零，不写负值）；
2. 枯落与呼吸：显式损耗事件；守恒式
   ``biomass = 初始 + Σgrowth − Σlitter − Σrespiration ± Σ繁殖转移``（§3.5，
   繁殖为配对转移，E4 摄食与人文采集加入后扩充同一等式）；
3. 退化与恢复：环境胁迫（气候因子含季节 × 水位档 × 旱情态）累积压力，
   mild/severe 即时迁移、恢复需连续滞回（06-vegetation §4.5：恢复慢于退化）；
4. 演替：biomass 持续达标上迁（森林类型由初始 WorldCover 类锚定）、
   低阈值即时下迁；
5. 繁殖扩散：成熟斑块产种，按 patch_id 序扩散至邻接承载有余斑块
   （配对转移，源扣减 = 实际定殖总量）。

状态唯一所有者：``EnvironmentState.vegetation_patches``（写入模式与
EcologyModule 池一致：先写事件、再改投影）。演替/恢复的连续计数与环境
压力是模块内部账（不进 WorldState、不进事件流；同 seed 由构造保证可复现）。

LOD（§3.7）：斑块经 ``LodManager.register(domain="environment", subject_id)``
登记，三档行为相同（档位不改变域规则语义）；coarse 降频登记 deferred（E6 前）。
"""
from __future__ import annotations

from vale.core.lod import DetailTier
from vale.core.world import PHASE_ECOLOGY, World
from vale.domains.environment.state import (
    DegradationState,
    VegetationPatchState,
)
from vale.domains.environment.terrain import ensure_terrain_cells

# Seed v2 契约：30 m 像元（P0 冻结；与 world.vegetation_seed 同一口径常量）。
_CELL_AREA_M2 = 900.0

# 演替链（机制常量，数值全部在配置）：裸地 → 草本 → 灌木 → 森林。
# 森林类型（conifer/broadleaf）为链顶；针/阔由斑块初始 WorldCover 类锚定。
FOREST_TYPES = frozenset({"conifer", "broadleaf"})
_PREDECESSOR = {"herb": "bare", "shrub": "herb", "conifer": "shrub", "broadleaf": "shrub"}
_DEGRADATION_RANK = {
    DegradationState.NORMAL: 0,
    DegradationState.MILD: 1,
    DegradationState.SEVERE: 2,
    DegradationState.EXHAUSTED: 3,
}
_PREVIOUS_LEVEL = {
    DegradationState.MILD: DegradationState.NORMAL,
    DegradationState.SEVERE: DegradationState.MILD,
    DegradationState.EXHAUSTED: DegradationState.SEVERE,
}


def _capacity(type_params, area_px: int) -> float:
    return type_params.max_biomass_per_m2 * area_px * _CELL_AREA_M2


def _set_biomass(patch: VegetationPatchState, value: float, capacity: float) -> None:
    """写入生物量并同步派生覆盖度（cover = biomass / capacity，§3.1）。"""
    patch.biomass = round(max(0.0, value), 6)
    patch.cover = round(min(1.0, patch.biomass / capacity), 6)


def _temp_response(temperature, temp_c: float) -> float:
    """分段线性温度响应：min 处 0 → optimal 处 1 → max 处 0（区间外为 0）。"""
    if temp_c <= temperature.min_c or temp_c >= temperature.max_c:
        return 0.0
    if temp_c <= temperature.optimal_c:
        return (temp_c - temperature.min_c) / (temperature.optimal_c - temperature.min_c)
    return (temperature.max_c - temp_c) / (temperature.max_c - temperature.optimal_c)


def _lod_tier(world: World, patch_id: str) -> DetailTier:
    """读当前档位；未配置 LOD / 未求值时按 NORMAL（uniform 缺省不受影响）。"""
    manager = getattr(world, "lod", None)
    if manager is None:
        return DetailTier.NORMAL
    try:
        return manager.tier_of(f"environment:{patch_id}")
    except KeyError:
        return DetailTier.NORMAL


def _water_factor(world, params):
    """Wild vegetation draws on root-zone moisture, capped at field capacity."""
    env = world.state.environment
    basin = world.config.natural_params.hydrology_evolution.catchment
    if basin is None or env.soil_water_mm is None:
        return params.water_factor_by_gear[env.irrigation_gear]
    field_capacity = basin.soil_capacity_mm * basin.field_capacity_fraction
    return min(1.0, max(0.0, env.soil_water_mm / field_capacity))


class VegetationModule:
    name = "vegetation"
    phase = PHASE_ECOLOGY
    depends_on = ["climate", "ecology"]

    def __init__(self) -> None:
        self._bootstrapped = False
        self._soil_factor: float | None = None
        # 模块内部账（不进 WorldState）：演替上迁连续达标、恢复连续缓解、
        # 环境胁迫压力；同 seed 同事件流由构造保证（§3.6）。
        self._sustained: dict[str, int] = {}
        self._relief: dict[str, int] = {}
        self._pressure: dict[str, float] = {}
        self._forest_anchor: dict[str, str] = {}

    # ------------------------------------------------------------------
    # 引导（§5.2：装配期冻结目录 → 首 tick 逐块宣告，对齐 resource_pool_initialized）
    # ------------------------------------------------------------------
    def step(self, world: World) -> None:
        params = getattr(world.config.natural_params, "vegetation", None)
        if params is None:
            raise ValueError("vegetation 模块已注册但 natural_params 缺少 vegetation 节")
        if not self._bootstrapped:
            self._bootstrap(world, params)
            return
        self._evolve(world, params)

    def _bootstrap(self, world: World, params) -> None:
        ensure_terrain_cells(world)
        env = world.state.environment
        catalog = getattr(world, "vegetation_catalog", None)
        if catalog is None:
            raise ValueError(
                "vegetation 模块已注册但 world 未携带植被斑块目录"
                "（需要 environment_seed 配置；build_world 装配期转换）"
            )
        if not env.terrain_cells:
            raise ValueError(
                "vegetation 需要 terrain_cells 的静态 soil_fertility"
                "（土壤未按像元接入，用全局均值的线性映射）"
            )
        fertility_mean = sum(
            cell.soil_fertility for cell in env.terrain_cells.values()
        ) / len(env.terrain_cells)
        self._soil_factor = params.soil.min_factor + (
            params.soil.max_factor - params.soil.min_factor
        ) * fertility_mean
        cover_map = {int(code): str(ctype) for code, ctype in params.aggregation.worldcover_map.items()}
        manager = getattr(world, "lod", None)
        patches = env.vegetation_patches
        for spec in catalog.patches:
            type_params = params.types[spec.community_type]
            capacity = _capacity(type_params, spec.area_px)
            patch = VegetationPatchState(
                patch_id=spec.patch_id,
                community_type=spec.community_type,
                biomass=spec.biomass,
                cover=round(min(1.0, spec.biomass / capacity), 6),
                degradation_state=DegradationState.NORMAL,
                litter=0.0,
                area_px=spec.area_px,
                neighbors=spec.neighbors,
            )
            patches[spec.patch_id] = patch
            # 演替森林锚：初始 WorldCover 类为森林 → 该类型；否则配置默认。
            anchor = cover_map.get(spec.initial_class, params.forest_anchor_default)
            self._forest_anchor[spec.patch_id] = (
                anchor if anchor in FOREST_TYPES else params.forest_anchor_default
            )
            self._sustained[spec.patch_id] = 0
            self._relief[spec.patch_id] = 0
            self._pressure[spec.patch_id] = 0.0
            if manager is not None:
                manager.register("environment", spec.patch_id)
            world.event_log.append(
                world.current_tick, "vegetation_patch_initialized", patch.model_dump(mode="json")
            )
        self._bootstrapped = True

    # ------------------------------------------------------------------
    # 每 tick 演化
    # ------------------------------------------------------------------
    def _evolve(self, world: World, params) -> None:
        env = world.state.environment
        climate = env.climate
        if climate is None:
            raise ValueError("vegetation 依赖 climate 快照（调度顺序：climate 先于 vegetation）")
        season = climate.season.value
        climate_factor = params.season_weight[season] * _temp_response(
            params.temperature, climate.temperature_c
        )
        water_factor = _water_factor(world, params)
        stress_factor = params.stress_factor_by_drought[climate.drought_state.value]
        soil_factor = self._soil_factor if self._soil_factor is not None else 0.0
        # 环境胁迫（退化驱动）：旱情态 × 可用水分 × 季节。
        env_stress = climate_factor * water_factor * stress_factor

        patches = env.vegetation_patches
        for patch_id in sorted(patches):
            patch = patches[patch_id]
            # LOD 三档行为相同（§3.7）：读取档位但不改变结算语义。
            _lod_tier(world, patch_id)
            type_params = params.types[patch.community_type]
            capacity = _capacity(type_params, patch.area_px)

            # 1) 生长（初级生产：唯一外部输入声明，ADR 010 §2.5.7）
            # base_growth_per_day 为 kg/m²/日，乘面积（m²）换算为斑块总量（kg）；
            # 再夹到承载余量（封顶后 growth 趋零，不越承载、不写负值）。
            headroom = max(0.0, 1.0 - patch.biomass / capacity)
            raw_growth = (
                type_params.base_growth_per_day
                * climate_factor
                * water_factor
                * soil_factor
                * stress_factor
                * headroom
                * patch.area_px
                * _CELL_AREA_M2
            )
            # An empty patch must receive biomass from a neighbouring seed source first.
            growth = round(min(raw_growth, capacity - patch.biomass), 6) if patch.biomass > 0 else 0.0
            if growth > 0.0:
                stock_before = patch.biomass
                _set_biomass(patch, stock_before + growth, capacity)
                world.event_log.append(
                    world.current_tick,
                    "vegetation_grown",
                    {
                        "patch_id": patch_id,
                        "amount": growth,
                        "stock_before": round(stock_before, 6),
                        "stock_after": patch.biomass,
                        "cover": patch.cover,
                        "factor": {
                            "climate": round(climate_factor, 6),
                            "water": round(water_factor, 6),
                            "soil": round(soil_factor, 6),
                            "stress": round(stress_factor, 6),
                        },
                    },
                )

            # 2) 枯落与呼吸（显式损耗事件，不静默蒸发）
            respiration_rate = params.respiration_rate[patch.community_type]
            loss_rate = respiration_rate + params.litter_rate[patch.community_type]
            total_loss = round(min(1.0, loss_rate) * patch.biomass, 6)
            if total_loss > 0.0:
                # 先按总损耗舍入，再分配给呼吸和枯落，避免两个半单位同时舍去。
                applied_resp = min(round(respiration_rate * patch.biomass, 6), total_loss)
                applied_litter = round(total_loss - applied_resp, 6)
                _set_biomass(patch, patch.biomass - total_loss, capacity)
                patch.litter = round(patch.litter + applied_litter, 6)
                world.event_log.append(
                    world.current_tick,
                    "vegetation_litter_fallen",
                    {
                        "patch_id": patch_id,
                        "litter_amount": applied_litter,
                        "respiration_amount": applied_resp,
                        "biomass_after": patch.biomass,
                        "litter_after": patch.litter,
                        "cover": patch.cover,
                    },
                )

            # 3) 退化与恢复（压力累积/阈值迁移）
            self._degrade_or_recover(world, patch, params, env_stress, season)

            # 4) 演替（滞回上迁 / 即时下迁）
            self._succession(world, patch, params)

        # 5) 繁殖扩散（全部斑块结算后按 patch_id 序，配对转移）
        self._colonize(world, params)

    def _degrade_or_recover(self, world: World, patch: VegetationPatchState, params,
                            env_stress: float, season: str) -> None:
        pressure_params = params.pressure
        patch_id = patch.patch_id
        pressure = self._pressure.get(patch_id, 0.0)
        if env_stress < pressure_params.normal_threshold:
            pressure += (pressure_params.normal_threshold - env_stress) * pressure_params.accumulation_rate
        else:
            pressure = max(0.0, pressure - pressure_params.decay_rate)
        self._pressure[patch_id] = pressure

        current = patch.degradation_state
        driver = {
            "pressure": round(pressure, 6),
            "stress_factor": round(env_stress, 6),
            "season": season,
        }
        if patch.biomass <= 0.0:
            # 耗尽：存量归零即时判定（regeneration.md §4.4）。
            if current != DegradationState.EXHAUSTED:
                patch.degradation_state = DegradationState.EXHAUSTED
                self._relief[patch_id] = 0
                world.event_log.append(
                    world.current_tick,
                    "vegetation_degraded",
                    {"patch_id": patch_id, "from": current.value,
                     "to": DegradationState.EXHAUSTED.value, **driver},
                )
            return
        if pressure >= pressure_params.mild_threshold:
            # 胁迫带：退化即时判定（只升不降，恢复须经正常带滞回）。
            self._relief[patch_id] = 0
            target = (
                DegradationState.SEVERE
                if pressure >= pressure_params.severe_threshold
                else DegradationState.MILD
            )
            if _DEGRADATION_RANK[target] > _DEGRADATION_RANK[current]:
                patch.degradation_state = target
                world.event_log.append(
                    world.current_tick,
                    "vegetation_degraded",
                    {"patch_id": patch_id, "from": current.value, "to": target.value, **driver},
                )
            return
        # 正常带：恢复需连续滞回（§4.5：恢复慢于退化），逐级回升。
        if _DEGRADATION_RANK[current] > 0:
            self._relief[patch_id] = self._relief.get(patch_id, 0) + 1
            if self._relief[patch_id] >= pressure_params.recovery_lag_ticks:
                target = _PREVIOUS_LEVEL[current]
                patch.degradation_state = target
                self._relief[patch_id] = 0
                world.event_log.append(
                    world.current_tick,
                    "vegetation_recovered",
                    {"patch_id": patch_id, "from": current.value, "to": target.value, **driver},
                )
        else:
            self._relief[patch_id] = 0

    def _succession(self, world: World, patch: VegetationPatchState, params) -> None:
        patch_id = patch.patch_id
        type_params = params.types[patch.community_type]
        capacity = _capacity(type_params, patch.area_px)
        ratio = patch.biomass / capacity
        if patch.community_type in FOREST_TYPES:
            successor = None
        elif patch.community_type == "shrub":
            successor = self._forest_anchor.get(patch_id, params.forest_anchor_default)
        else:
            successor = {"bare": "herb", "herb": "shrub"}[patch.community_type]
        if successor is not None:
            if ratio >= type_params.succession_up_threshold_ratio:
                self._sustained[patch_id] = self._sustained.get(patch_id, 0) + 1
                if self._sustained[patch_id] >= type_params.succession_up_sustained_ticks:
                    self._sustained[patch_id] = 0
                    self._migrate_type(world, patch, params, successor, "sustained")
            else:
                self._sustained[patch_id] = 0
        if ratio < type_params.succession_down_threshold_ratio:
            predecessor = _PREDECESSOR.get(patch.community_type)
            if predecessor is not None:
                self._sustained[patch_id] = 0
                self._migrate_type(world, patch, params, predecessor, "decline")

    def _migrate_type(self, world: World, patch: VegetationPatchState, params,
                      target_type: str, cause: str) -> None:
        """类型迁移（演替）：biomass 连续、按新类型重算派生 cover。"""
        from_type = patch.community_type
        patch.community_type = target_type
        _set_biomass(patch, patch.biomass, _capacity(params.types[target_type], patch.area_px))
        world.event_log.append(
            world.current_tick,
            "vegetation_succession",
            {
                "patch_id": patch.patch_id,
                "from_type": from_type,
                "to_type": target_type,
                "cause": cause,
                "biomass": patch.biomass,
                "cover": patch.cover,
            },
        )

    # ------------------------------------------------------------------
    # 繁殖扩散（§3.3：确定性邻接序，配对转移）
    # ------------------------------------------------------------------
    def _colonize(self, world: World, params) -> None:
        env = world.state.environment
        patches = env.vegetation_patches
        for patch_id in sorted(patches):
            source = patches[patch_id]
            source_params = params.types[source.community_type]
            source_capacity = _capacity(source_params, source.area_px)
            if (
                source_params.seed_output_coefficient <= 0.0
                or source.biomass < source_params.maturity_ratio * source_capacity
            ):
                continue
            candidates = []
            for neighbor_id in source.neighbors:  # 邻接表已按 patch_id 升序冻结
                target = patches.get(neighbor_id)
                if target is None:
                    continue
                target_params = params.types[target.community_type]
                target_capacity = _capacity(target_params, target.area_px)
                headroom = target_capacity - target.biomass
                if headroom > 0.0:
                    candidates.append((target, target_capacity, headroom))
            if not candidates:
                continue
            budget = source_params.seed_output_coefficient * source.biomass
            share = budget / len(candidates)
            for target, target_capacity, headroom in candidates:
                # 定殖量受目标承载余量与源存量夹取；未定殖部分不物化（种子萌发失败）。
                amount = round(min(share, headroom, source.biomass), 6)
                if amount <= 0.0:
                    continue
                source_before = source.biomass
                target_before = target.biomass
                _set_biomass(source, source_before - amount, source_capacity)
                _set_biomass(target, target_before + amount, target_capacity)
                world.event_log.append(
                    world.current_tick,
                    "vegetation_colonized",
                    {
                        "source_patch": patch_id,
                        "target_patch": target.patch_id,
                        "amount": amount,
                        "source_biomass_after": source.biomass,
                        "target_biomass_after": target.biomass,
                        "source_cover_after": source.cover,
                        "target_cover_after": target.cover,
                    },
                )


# ----------------------------------------------------------------------
# E4 摄食结算（02 文档 §4：Environment 所有者；经 ForageImpact 契约调用）
# ----------------------------------------------------------------------
def apply_forage(world: World, patch_id: str, requested_kg: float, *,
                 species_id: str = "") -> float:
    """鸟取食结算：扣减斑块生物量，写 ``vegetation_foraged``，返回实际取食 kg。

    守恒式扩充（§3.5）：``biomass = 初始 + Σgrowth − Σlitter − Σrespiration
    − Σforaged ± Σ繁殖转移``。调用方（Wildlife）按 ``forage_seed_share`` 算好
    requested；本函数只做库存夹取（不越存量、不写负值），不读 wildlife 配置
    （单向契约）。
    """
    if requested_kg <= 0.0:
        return 0.0
    patch = world.state.environment.vegetation_patches.get(patch_id)
    if patch is None:
        return 0.0
    params = getattr(world.config.natural_params, "vegetation", None)
    if params is None:
        return 0.0
    capacity = _capacity(params.types[patch.community_type], patch.area_px)
    granted = round(min(requested_kg, patch.biomass), 6)
    if granted <= 0.0:
        return 0.0
    stock_before = patch.biomass
    _set_biomass(patch, stock_before - granted, capacity)
    world.event_log.append(
        world.current_tick,
        "vegetation_foraged",
        {
            "patch_id": patch_id,
            "species_id": species_id,
            "requested": round(requested_kg, 6),
            "granted": granted,
            "stock_before": round(stock_before, 6),
            "stock_after": patch.biomass,
            "cover": patch.cover,
        },
    )
    return granted
