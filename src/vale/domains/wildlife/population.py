"""E4 鸟类聚合种群与行为模块（02 文档 §3；Wildlife 侧所有者）。

单元 = 植被斑块 × 物种（``unit_id = "{patch_id}:{species_id}"``），不建逐个体，
用成体/幼体两桶 + 成熟进度表达年龄结构（ADR 010 §2.3 最小可表达形式）。

能量：摄食补（经 ``ForageImpact`` 单向请求 Environment 扣斑块）、基础消耗扣；
阈值触发繁殖/饿死。行为：季节迁徙（日历）、邻域扩散、伯劳→雀类最小捕食。
所有数量迁移写事件，回放可重建终态；零随机，LOD 三档同行为（coarse 降频
仅登记 deferred，不改语义）。

唯一所有者 ``domains.wildlife.population``；不直写 ``state.environment``
（经 EnvironmentQuery 只读 + ForageImpact 写），gate 16 静态扫描保证。
"""

from __future__ import annotations

from collections import Counter
from math import floor

from vale.contracts.impacts import ForageImpact
from vale.contracts.queries import EnvironmentQuery
from vale.core.world import PHASE_WILDLIFE, World
from vale.domains.wildlife.state import ActivityState, BirdPopulationState

# 饮水胁迫（02 文档 §3.2：只读水位阈值，低于阈值提高消耗系数；不写水源库存）。
# [调参][待外置] 文档 §7 未列此键，先模块常量，后续移入 wildlife-params.yaml。
_WATER_STRESS_THRESHOLD = 0.3
_WATER_STRESS_LOSS_MULT = 1.5

_EVENT_TYPES = {
    "wildlife_population_initialized",
    "wildlife_born",
    "wildlife_died",
    "wildlife_fed",
    "wildlife_matured",  # 实现补充：年龄结构迁移（回放一致性所需）
    "wildlife_predated",
    "wildlife_consumed",  # 实现补充：每 tick 能量消耗（回放重建 energy_ratio 所需）
    "wildlife_migrated",
    "wildlife_activity_changed",
    "wildlife_diffused",
}


def unit_id(patch_id: str, species_id: str) -> str:
    return f"{patch_id}:{species_id}"


def _capacity(world: World, params, patch_id: str, species_id: str) -> float:
    """斑块 × 物种承载量（成体等量）= 面积 × capacity_per_ha × 栖息适宜度。"""
    sp = params.species[species_id]
    area_ha = EnvironmentQuery.patch_area_ha(world, patch_id)
    ct = EnvironmentQuery.patch_community_type(world, patch_id)
    suit = params.habitat_suitability.get(ct, 0.0)
    return area_ha * sp.capacity_per_ha * suit


class WildlifePopulationModule:
    """E4 鸟类种群与行为模块（phase=wildlife，依赖气候/生态/动物池）。"""

    name = "wildlife_population"
    phase = PHASE_WILDLIFE
    depends_on = ["climate", "ecology", "wildlife"]

    def __init__(self) -> None:
        self._bootstrapped = False
        self._last_season: str | None = None
        self._starvation: dict[str, int] = {}
        self._next_breeding: dict[str, int] = {}
        self._death_acc: dict[str, float] = {}
        self._death_acc_juv: dict[str, float] = {}
        self._encounters: dict[tuple[str, str], float] = {}

    # ------------------------------------------------------------------
    # step 入口
    # ------------------------------------------------------------------
    def step(self, world: World) -> None:
        params = getattr(world.config, "wildlife_params", None)
        if params is None:
            raise ValueError(
                "wildlife_population 模块需要 world.config.wildlife_params；"
                "未配置 wildlife-params.yaml 不应注册本模块。"
            )
        # LOD 三档同行为（coarse 降频仅登记 deferred，不改语义）。
        lod = getattr(world, "lod", None)
        if lod is not None:
            lod.record_module_start(self.name, world.current_tick)
            if self._bootstrapped and lod.is_deferred(self.name, world.current_tick):
                return
        if not self._bootstrapped:
            self._bootstrap(world, params)
            return
        self._evolve(world, params)

    # ------------------------------------------------------------------
    # 引导：斑块 × 物种建单元
    # ------------------------------------------------------------------
    def _bootstrap(self, world: World, params) -> None:
        catalog = getattr(world, "wildlife_species_catalog", None)
        if catalog is None:
            raise ValueError(
                "wildlife_population 引导缺 world.wildlife_species_catalog："
                "assembly.build_world 未装配目录。"
            )
        pops = world.state.wildlife.populations
        season = EnvironmentQuery.season_name(world)
        manager = getattr(world, "lod", None)
        for patch_id in EnvironmentQuery.vegetation_patch_ids(world):
            area_ha = EnvironmentQuery.patch_area_ha(world, patch_id)
            if area_ha <= 0:
                continue
            for species_id in sorted(catalog.species):
                density = params.initial_density_per_ha.get(species_id, 0.0)
                adults = int(round(density * area_ha))
                if adults < 1:
                    continue
                sp = params.species[species_id]
                activity = self._initial_activity(sp, season)
                uid = unit_id(patch_id, species_id)
                pop = BirdPopulationState(
                    unit_id=uid,
                    patch_id=patch_id,
                    species_id=species_id,
                    adults=adults,
                    juveniles=0,
                    age_progress=0.0,
                    energy_ratio=params.initial_energy_ratio,
                    activity_state=activity,
                    last_change_tick=world.current_tick,
                )
                pops[uid] = pop
                self._starvation[uid] = 0
                self._next_breeding[uid] = world.current_tick
                self._death_acc[uid] = 0.0
                self._death_acc_juv[uid] = 0.0
                if manager is not None:
                    manager.register("wildlife", uid)
                world.event_log.append(
                    world.current_tick,
                    "wildlife_population_initialized",
                    pop.model_dump(mode="json"),
                )
        self._last_season = season
        self._bootstrapped = True

    @staticmethod
    def _initial_activity(sp, season: str) -> ActivityState:
        cal = sp.migration_calendar
        if cal and cal.get(season) == "out":
            return ActivityState.ABSENT
        return ActivityState.ACTIVE

    # ------------------------------------------------------------------
    # 演化主循环
    # ------------------------------------------------------------------
    def _evolve(self, world: World, params) -> None:
        season = EnvironmentQuery.season_name(world)
        if season != self._last_season:
            self._handle_migration(world, params, season)
            self._last_season = season
        self._forage(world, params)
        self._consume(world, params)
        self._breed(world, params, season)
        self._mature(world, params)
        self._natural_death(world, params, season)
        self._diffuse(world, params)
        self._predate(world, params)
        for pop in world.state.wildlife.populations.values():
            pop.update_age(world.current_tick, params.species[pop.species_id].maturity_ticks)

    # ------------------------------------------------------------------
    # 1. 迁徙（季节边界事件）
    # ------------------------------------------------------------------
    def _handle_migration(self, world: World, params, new_season: str) -> None:
        pops = world.state.wildlife.populations
        for uid in sorted(pops):
            pop = pops[uid]
            sp = params.species[pop.species_id]
            if not sp.migration_calendar:
                continue
            op = sp.migration_calendar.get(new_season)
            if op == "out" and pop.activity_state != ActivityState.ABSENT:
                self._set_activity(world, pop, ActivityState.ABSENT, new_season, "out")
            elif op == "in" and pop.activity_state == ActivityState.ABSENT:
                # 迁入存活率扣减（确定性，向下取整）
                loss = int(pop.adults * (1.0 - sp.migration_survival_ratio))
                if loss > 0:
                    pop.adults = max(0, pop.adults - loss)
                    self._emit_died(world, pop, "migration", loss, loss, 0)
                self._set_activity(world, pop, ActivityState.ACTIVE, new_season, "in")

    def _set_activity(self, world, pop, new_state: ActivityState, season: str,
                      direction: str) -> None:
        old = pop.activity_state
        pop.activity_state = new_state
        pop.last_change_tick = world.current_tick
        world.event_log.append(
            world.current_tick,
            "wildlife_migrated",
            {
                "unit_id": pop.unit_id,
                "patch_id": pop.patch_id,
                "species_id": pop.species_id,
                "direction": direction,
                "season": season,
                "activity_from": old.value,
                "activity_to": new_state.value,
                "adults": pop.adults,
                "juveniles": pop.juveniles,
            },
        )
        world.event_log.append(
            world.current_tick,
            "wildlife_activity_changed",
            {
                "unit_id": pop.unit_id,
                "patch_id": pop.patch_id,
                "species_id": pop.species_id,
                "from": old.value,
                "to": new_state.value,
                "season": season,
            },
        )

    # ------------------------------------------------------------------
    # 2. 摄食（经 ForageImpact 单向请求 Environment）
    # ------------------------------------------------------------------
    def _forage(self, world: World, params) -> None:
        pops = world.state.wildlife.populations
        demand_by_unit = {}
        remaining = Counter()
        for uid in sorted(pops):
            pop = pops[uid]
            if pop.activity_state == ActivityState.ABSENT:
                continue
            if world.wildlife_species_catalog.species[pop.species_id].diet == "carnivore":
                continue
            headcount = pop.adults + pop.juveniles
            if headcount <= 0:
                continue
            sp = params.species[pop.species_id]
            demand = (
                pop.adults * sp.intake_kg_per_day
                + pop.juveniles * sp.intake_kg_per_day * sp.juvenile_intake_ratio
            )
            demand_by_unit[uid] = round(demand * 1e6)
            remaining[pop.patch_id] += demand_by_unit[uid]
        # One edible fraction per patch per day. Divide in millionths of a kg.
        budget = {key: floor(EnvironmentQuery.patch_biomass(world, key) * params.forage_seed_share * 1e6)
                  for key in remaining}
        for uid, units in demand_by_unit.items():
            pop = pops[uid]
            sp = params.species[pop.species_id]
            headcount = pop.adults + pop.juveniles
            patch = pop.patch_id
            allocation = min(units, units * budget[patch] // max(1, remaining[patch]))
            remaining[patch] -= units
            budget[patch] -= allocation
            demand = units / 1e6
            requested = allocation / 1e6
            granted = ForageImpact.forage(
                world, pop.patch_id, requested, species_id=pop.species_id
            )
            before = pop.energy_ratio
            if granted > 0:
                gain = granted * sp.energy_per_kg / headcount
                pop.energy_ratio = round(min(1.0, before + gain), 6)
            world.event_log.append(
                world.current_tick,
                "wildlife_fed",
                {
                    "unit_id": pop.unit_id,
                    "patch_id": pop.patch_id,
                    "species_id": pop.species_id,
                    "demand": round(demand, 6),
                    "requested": requested,
                    "granted": round(granted, 6),
                    "energy_before": round(before, 6),
                    "energy_after": pop.energy_ratio,
                },
            )

    # ------------------------------------------------------------------
    # 3. 能量消耗 + 饿死
    # ------------------------------------------------------------------
    def _consume(self, world: World, params) -> None:
        pops = world.state.wildlife.populations
        water = EnvironmentQuery.water_level_ratio(world)
        water_mult = (
            _WATER_STRESS_LOSS_MULT if water < _WATER_STRESS_THRESHOLD else 1.0
        )
        for uid in sorted(pops):
            pop = pops[uid]
            if pop.activity_state == ActivityState.ABSENT:
                continue
            if pop.adults + pop.juveniles <= 0:
                continue
            sp = params.species[pop.species_id]
            before = pop.energy_ratio
            pop.energy_ratio = round(max(0.0, before - sp.basal_loss_per_day * water_mult), 6)
            world.event_log.append(
                world.current_tick,
                "wildlife_consumed",
                {
                    "unit_id": pop.unit_id,
                    "patch_id": pop.patch_id,
                    "species_id": pop.species_id,
                    "energy_before": round(before, 6),
                    "energy_after": pop.energy_ratio,
                    "water_stress": water_mult > 1.0,
                },
            )
            if pop.energy_ratio <= 0.0:
                self._starvation[uid] = self._starvation.get(uid, 0) + 1
                if self._starvation[uid] >= sp.starvation_ticks:
                    dead_a, dead_j = pop.adults, pop.juveniles
                    pop.adults = 0
                    pop.lose_young(dead_j)
                    self._starvation[uid] = 0
                    self._emit_died(world, pop, "starvation", dead_a + dead_j, dead_a, dead_j)
            else:
                self._starvation[uid] = 0

    # ------------------------------------------------------------------
    # 4. 繁殖（密度抑制，不越承载）
    # ------------------------------------------------------------------
    def _brood_count(self, pop, sp) -> int:
        return pop.adults // 2

    def _breed(self, world: World, params, season: str) -> None:
        pops = world.state.wildlife.populations
        for uid in sorted(pops):
            pop = pops[uid]
            if pop.activity_state == ActivityState.ABSENT:
                continue
            sp = params.species[pop.species_id]
            if season not in sp.breeding_seasons:
                continue
            if pop.adults < sp.min_adults:
                continue
            if pop.energy_ratio < sp.breeding_energy_threshold:
                continue
            if world.current_tick < self._next_breeding.get(uid, 0):
                continue
            cap = _capacity(world, params, pop.patch_id, pop.species_id)
            if cap <= 0:
                continue
            headcount = pop.adults + pop.juveniles
            occupy = headcount / cap
            birth_mod = max(0.0, 1.0 - occupy * sp.density_birth_decay)
            n = int(round(self._brood_count(pop, sp) * sp.offspring_per_brood * birth_mod))
            headroom = int(max(0, cap - headcount))
            n = max(0, min(n, headroom))
            if n > 0:
                pop.juveniles += n
                due = world.current_tick + sp.maturity_ticks
                pop.cohorts[due] = pop.cohorts.get(due, 0) + n
                pop.energy_ratio = round(
                    max(0.0, pop.energy_ratio - sp.breeding_energy_threshold * 0.5), 6
                )
                self._next_breeding[uid] = world.current_tick + sp.breeding_interval_ticks
                pop.last_change_tick = world.current_tick
                world.event_log.append(
                    world.current_tick,
                    "wildlife_born",
                    {
                        "unit_id": pop.unit_id,
                        "patch_id": pop.patch_id,
                        "species_id": pop.species_id,
                        "count": n,
                        "maturity_tick": due,
                        "adults_after": pop.adults,
                        "juveniles_after": pop.juveniles,
                        "energy_after": pop.energy_ratio,
                    },
                )

    # ------------------------------------------------------------------
    # 5. 成熟（幼体 → 成体；实现补充事件 wildlife_matured）
    # ------------------------------------------------------------------
    def _mature(self, world: World, params) -> None:
        pops = world.state.wildlife.populations
        for uid in sorted(pops):
            pop = pops[uid]
            if pop.juveniles <= 0:
                continue
            for due in sorted(t for t in pop.cohorts if t <= world.current_tick):
                matured = pop.cohorts.pop(due)
                pop.adults += matured
                pop.juveniles -= matured
                pop.last_change_tick = world.current_tick
                world.event_log.append(
                    world.current_tick,
                    "wildlife_matured",
                    {
                        "unit_id": pop.unit_id,
                        "patch_id": pop.patch_id,
                        "species_id": pop.species_id,
                        "count": matured,
                        "maturity_tick": due,
                        "adults_after": pop.adults,
                        "juveniles_after": pop.juveniles,
                    },
                )

    # ------------------------------------------------------------------
    # 6. 自然死亡（确定性累计折算，跨 1 记一次）
    # ------------------------------------------------------------------
    def _natural_death(self, world: World, params, season: str) -> None:
        pops = world.state.wildlife.populations
        for uid in sorted(pops):
            pop = pops[uid]
            if pop.adults + pop.juveniles <= 0:
                continue
            sp = params.species[pop.species_id]
            rate = sp.mortality_rate_by_season[season]
            acc = self._death_acc.get(uid, 0.0) + rate * pop.adults
            adult_dead = min(int(acc), pop.adults)
            self._death_acc[uid] = acc - adult_dead
            accj = self._death_acc_juv.get(uid, 0.0) + rate * sp.juvenile_mortality_multiplier * pop.juveniles
            juv_dead = min(int(accj), pop.juveniles)
            self._death_acc_juv[uid] = accj - juv_dead
            if adult_dead + juv_dead > 0:
                pop.adults -= adult_dead
                pop.lose_young(juv_dead)
                pop.last_change_tick = world.current_tick
                self._emit_died(
                    world, pop, "natural", adult_dead + juv_dead, adult_dead, juv_dead
                )

    def _emit_died(self, world, pop, cause: str, count: int,
                   adults_dead: int, juveniles_dead: int) -> None:
        world.event_log.append(
            world.current_tick,
            "wildlife_died",
            {
                "unit_id": pop.unit_id,
                "patch_id": pop.patch_id,
                "species_id": pop.species_id,
                "cause": cause,
                "count": count,
                "adults_dead": adults_dead,
                "juveniles_dead": juveniles_dead,
                "adults_after": pop.adults,
                "juveniles_after": pop.juveniles,
            },
        )

    # ------------------------------------------------------------------
    # 7. 邻域扩散（能量低或承载满 → 向承载有余邻斑扩散 1 只成体）
    # ------------------------------------------------------------------
    def _diffuse(self, world: World, params) -> None:
        pops = world.state.wildlife.populations
        for uid in sorted(pops):
            pop = pops[uid]
            if pop.activity_state == ActivityState.ABSENT or pop.adults <= 0:
                continue
            cap = _capacity(world, params, pop.patch_id, pop.species_id)
            headcount = pop.adults + pop.juveniles
            occupy = headcount / cap if cap > 0 else 1.0
            stressed = (
                pop.energy_ratio < params.diffusion_energy_threshold
                or occupy > params.diffusion_cap_ratio
            )
            if not stressed:
                continue
            for nb in EnvironmentQuery.patch_neighbors(world, pop.patch_id):
                nb_cap = _capacity(world, params, nb, pop.species_id)
                if nb_cap <= 0:
                    continue
                target_id = unit_id(nb, pop.species_id)
                target = pops.get(target_id)
                if target is not None and target.activity_state == ActivityState.ABSENT:
                    continue
                target_count = (target.adults + target.juveniles) if target is not None else 0
                if target_count + 1 > nb_cap:
                    continue
                pop.adults -= 1
                if target is None:
                    target = BirdPopulationState(
                        unit_id=target_id,
                        patch_id=nb,
                        species_id=pop.species_id,
                        adults=0,
                        juveniles=0,
                        age_progress=0.0,
                        energy_ratio=pop.energy_ratio,
                        activity_state=ActivityState.ACTIVE,
                        last_change_tick=world.current_tick,
                    )
                    pops[target_id] = target
                    self._starvation[target_id] = 0
                    self._next_breeding[target_id] = world.current_tick
                    self._death_acc[target_id] = 0.0
                    self._death_acc_juv[target_id] = 0.0
                    manager = getattr(world, "lod", None)
                    if manager is not None:
                        manager.register("wildlife", target_id)
                    world.event_log.append(
                        world.current_tick,
                        "wildlife_population_initialized",
                        target.model_dump(mode="json"),
                    )
                target.energy_ratio = round(
                    (target.energy_ratio * target_count + pop.energy_ratio) / (target_count + 1), 6
                )
                target.adults += 1
                world.event_log.append(
                    world.current_tick,
                    "wildlife_diffused",
                    {
                        "unit_id": pop.unit_id,
                        "patch_id": pop.patch_id,
                        "species_id": pop.species_id,
                        "to_patch": nb,
                        "count": 1,
                        "source_adults_after": pop.adults,
                        "target_adults_after": target.adults,
                        "target_energy_after": target.energy_ratio,
                    },
                )
                break

    # ------------------------------------------------------------------
    # 8. 捕食（伯劳→雀类最小捕食；同斑及邻斑，优先吃幼体）
    # ------------------------------------------------------------------
    def _encounter_limit(self, world, params, pred, link, scope) -> int:
        """按可搜索栖息地的猎物占用率估算每日相遇次数，小数留给下一日。"""
        pops = world.state.wildlife.populations
        available = capacity = 0
        for patch in scope:
            capacity += _capacity(world, params, patch, link.prey)
            prey = pops.get(unit_id(patch, link.prey))
            if prey is not None and prey.activity_state != ActivityState.ABSENT:
                available += prey.adults + prey.juveniles
        if not available or not capacity:
            return 0
        key = pred.unit_id, link.prey
        expected = pred.adults * link.max_prey_per_tick * min(1.0, available / capacity)
        total = self._encounters.get(key, 0.0) + expected
        self._encounters[key] = total - int(total)
        return int(total)

    def _predate(self, world: World, params) -> None:
        pops = world.state.wildlife.populations
        for link in params.predation:
            predator_units = [
                uid for uid in sorted(pops)
                if pops[uid].species_id == link.predator
                and pops[uid].activity_state != ActivityState.ABSENT
                and pops[uid].adults > 0
            ]
            for puid in predator_units:
                pred = pops[puid]
                scope = [pred.patch_id] + list(
                    EnvironmentQuery.patch_neighbors(world, pred.patch_id)
                )
                # 同一群体跨猎物共享能量缺口，不能对每个物种重复吃满。
                deficit = (1.0 - pred.energy_ratio) * (pred.adults + pred.juveniles)
                if deficit <= 0 or link.energy_per_prey <= 0:
                    continue
                max_catch = min(self._encounter_limit(world, params, pred, link, scope),
                                int(deficit / link.energy_per_prey + 1e-9))
                caught = 0
                for pid in scope:
                    if caught >= max_catch:
                        break
                    prey_id = unit_id(pid, link.prey)
                    prey = pops.get(prey_id)
                    if prey is None or prey.activity_state == ActivityState.ABSENT:
                        continue
                    available = prey.juveniles + prey.adults
                    if available <= 0:
                        continue
                    take = min(available, max_catch - caught)
                    juv_eat = min(prey.juveniles, take)
                    adult_eat = take - juv_eat
                    prey.lose_young(juv_eat)
                    prey.adults -= adult_eat
                    caught += take
                    prey.last_change_tick = world.current_tick
                    # 捕食者获能：每次捕食即时结算（与原循环后一次性结算数值等价，
                    # 因 pred 的成幼数在捕食中不变），写入事件供回放重建能量。
                    if take > 0:
                        gain = take * link.energy_per_prey / max(
                            1, pred.adults + pred.juveniles
                        )
                        pred.energy_ratio = round(
                            min(1.0, pred.energy_ratio + gain), 6
                        )
                    world.event_log.append(
                        world.current_tick,
                        "wildlife_predated",
                        {
                            "predator_unit": puid,
                            "predator_species": link.predator,
                            "predator_patch": pred.patch_id,
                            "predator_energy_after": pred.energy_ratio,
                            "prey_unit": prey_id,
                            "prey_species": link.prey,
                            "prey_patch": pid,
                            "count": take,
                            "juveniles_eaten": juv_eat,
                            "adults_eaten": adult_eat,
                            "prey_adults_after": prey.adults,
                            "prey_juveniles_after": prey.juveniles,
                        },
                    )
