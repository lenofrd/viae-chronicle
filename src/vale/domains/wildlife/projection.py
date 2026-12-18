"""动物领域事件投影（ADR 009 §2.2B；2026-11-21 裁决归属修正）。

重建 ``WildlifeState.pools``（fish / game 存量池）与
``WildlifeState.populations``（E4 鸟类聚合种群，斑块 × 物种单元）。
归属判定只看本领域容器与本领域资源类型常量：不是动物域的池显式
``return False``，交给下一个投影（环境域）。
"""
from __future__ import annotations

from vale.core.pools import WILDLIFE_RESOURCE_TYPES, ResourcePoolState
from vale.core.replay import ProjectionBase
from vale.domains.wildlife.state import ActivityState, BirdPopulationState


class WildlifeProjection(ProjectionBase):
    def finalize(self, state, last_tick: int, *, has_events: bool) -> None:
        params = self.config.wildlife_params
        if params is not None:
            for pop in state.wildlife.populations.values():
                if pop.cohorts:
                    pop.update_age(last_tick, params.species[pop.species_id].maturity_ticks)

    def _on_resource_pool_initialized(self, payload: dict, tick: int):
        data = dict(payload.get("pool") or {})
        if data.get("resource_type") not in WILDLIFE_RESOURCE_TYPES:
            return False  # 植被类池归环境域
        node_id = payload.get("resource_node")
        if node_id:
            self.state.wildlife.pools[node_id] = ResourcePoolState(**data)

    def _on_resource_regenerated(self, payload: dict, tick: int):
        pool = self.state.wildlife.pools.get(payload.get("resource_node"))
        if pool is None:
            return False
        if payload.get("stock_after") is not None:
            pool.current_stock = float(payload["stock_after"])

    def _on_resource_harvested(self, payload: dict, tick: int):
        pool = self.state.wildlife.pools.get(payload.get("resource_node"))
        if pool is None:
            return False
        if payload.get("stock_after") is not None:
            pool.current_stock = float(payload["stock_after"])
            pool.harvested_this_tick = float(payload.get("harvested_this_tick", 0.0))
            pool.harvest_tick = int(payload.get("harvest_tick", tick))

    # -- E4：鸟类聚合种群（10 类事件；有状态语义的全部投影）------------------ #
    def _bird_pop(self, unit_id):
        if not unit_id:
            return None
        return self.state.wildlife.populations.get(unit_id)

    def _on_wildlife_population_initialized(self, payload: dict, tick: int):
        uid = payload.get("unit_id")
        if not uid:
            return False
        try:
            self.state.wildlife.populations[uid] = BirdPopulationState(**payload)
        except (TypeError, ValueError):
            return False

    def _on_wildlife_born(self, payload: dict, tick: int):
        pop = self._bird_pop(payload.get("unit_id"))
        if pop is None:
            return False
        if "maturity_tick" in payload:
            due = payload["maturity_tick"]
            pop.cohorts[due] = pop.cohorts.get(due, 0) + payload["count"]
        if payload.get("adults_after") is not None:
            pop.adults = int(payload["adults_after"])
        if payload.get("juveniles_after") is not None:
            pop.juveniles = int(payload["juveniles_after"])
        if payload.get("energy_after") is not None:
            pop.energy_ratio = float(payload["energy_after"])

    def _on_wildlife_died(self, payload: dict, tick: int):
        pop = self._bird_pop(payload.get("unit_id"))
        if pop is None:
            return False
        if pop.cohorts:
            pop.lose_young(payload["juveniles_dead"])
        pop.adults = int(payload.get("adults_after", pop.adults))
        pop.juveniles = int(payload.get("juveniles_after", pop.juveniles))

    def _on_wildlife_fed(self, payload: dict, tick: int):
        pop = self._bird_pop(payload.get("unit_id"))
        if pop is None:
            return False
        if payload.get("energy_after") is not None:
            pop.energy_ratio = float(payload["energy_after"])

    def _on_wildlife_consumed(self, payload: dict, tick: int):
        pop = self._bird_pop(payload.get("unit_id"))
        if pop is None:
            return False
        if payload.get("energy_after") is not None:
            pop.energy_ratio = float(payload["energy_after"])

    def _on_wildlife_matured(self, payload: dict, tick: int):
        pop = self._bird_pop(payload.get("unit_id"))
        if pop is None:
            return False
        if "maturity_tick" in payload:
            pop.cohorts.pop(payload["maturity_tick"])
        pop.adults = int(payload.get("adults_after", pop.adults))
        pop.juveniles = int(payload.get("juveniles_after", pop.juveniles))
        pop.age_progress = 0.0  # 成熟事件重置进度（事件载荷未显式携带）

    def _on_wildlife_predated(self, payload: dict, tick: int):
        prey = self._bird_pop(payload.get("prey_unit"))
        if prey is not None and prey.cohorts:
            prey.lose_young(payload["juveniles_eaten"])
        if prey is not None:
            prey.adults = int(payload.get("prey_adults_after", prey.adults))
            prey.juveniles = int(payload.get("prey_juveniles_after", prey.juveniles))
        pred = self._bird_pop(payload.get("predator_unit"))
        if pred is not None and payload.get("predator_energy_after") is not None:
            pred.energy_ratio = float(payload["predator_energy_after"])

    def _on_wildlife_migrated(self, payload: dict, tick: int):
        pop = self._bird_pop(payload.get("unit_id"))
        if pop is None:
            return False
        if payload.get("activity_to") is not None:
            pop.activity_state = ActivityState(str(payload["activity_to"]))
        if payload.get("adults") is not None:
            pop.adults = int(payload["adults"])
        if payload.get("juveniles") is not None:
            pop.juveniles = int(payload["juveniles"])

    def _on_wildlife_activity_changed(self, payload: dict, tick: int):
        pop = self._bird_pop(payload.get("unit_id"))
        if pop is None:
            return False
        if payload.get("to") is not None:
            pop.activity_state = ActivityState(str(payload["to"]))

    def _on_wildlife_diffused(self, payload: dict, tick: int):
        src = self._bird_pop(payload.get("unit_id"))
        if src is not None and payload.get("source_adults_after") is not None:
            src.adults = int(payload["source_adults_after"])
        to_patch = payload.get("to_patch")
        sp = payload.get("species_id")
        if to_patch and sp:
            target = self._bird_pop(f"{to_patch}:{sp}")
            if target is not None and payload.get("target_adults_after") is not None:
                target.adults = int(payload["target_adults_after"])
                target.energy_ratio = float(payload.get("target_energy_after", target.energy_ratio))
