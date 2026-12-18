"""Reconcile patch biomass and bird populations from raw flows, not recorded endpoints."""
from collections import Counter
import json


class NatureAudit:
    def __init__(self):
        self.plants = Counter()
        self.adults = Counter()
        self.young = Counter()
        self.absent = set()
        self.bird_flows = Counter()
        self.plant_flows = Counter()
        self.errors = []
        self.checks = 0
        self.sources = {}
        self.end = None

    def check(self, tick, key, actual, expected):
        self.checks += 1
        if actual != expected:
            self.errors.append([tick, key, actual, expected])

    def observe(self, world, day):
        sql = """SELECT event_type, payload FROM events WHERE tick=?
                 AND (event_type GLOB 'vegetation_*' OR event_type GLOB 'wildlife_*'
                      OR event_type GLOB 'water_*' OR event_type='catchment_balance')
                 ORDER BY id"""
        eaten = Counter()
        harvested = Counter()
        edible = {}
        regenerated = 0
        balances = 0
        env = world.state.environment
        params = world.config.natural_params.hydrology_evolution.catchment
        for kind, raw in world.event_log.conn.execute(sql, (day,)):
            if kind in ("wildlife_consumed", "wildlife_activity_changed"):
                continue
            p = json.loads(raw)
            patch = p.get("patch_id")
            uid = p.get("unit_id")
            if kind == "water_source_initialized":
                node = p["water_node"]
                self.check(day, node, node in self.sources, False)
                self.sources[node] = p["source"]["current_stock"]
            elif kind in ("water_source_regenerated", "water_withdrawn"):
                node = p["water_node"]
                self.check(day, node, p["stock_before"], self.sources[node])
                amount = p["amount"]
                if kind == "water_source_regenerated":
                    regenerated += amount
                else:
                    amount = -amount
                self.sources[node] = round(self.sources[node] + amount, 6)
                self.check(day, node, p["stock_after"], self.sources[node])
            elif kind == "catchment_balance":
                balances += 1
                if self.end is not None:
                    self.check(day, "soil opening", p["soil_before"], self.end[0])
                    self.check(day, "aquifer opening", round(p["aquifer_before"]-self.end[1], 9), 0)
                self.check(day, "rain", p["rain"], env.climate.precipitation_mm)
                self.check(day, "well recharge", regenerated, p["to_sources"])
                soil = p["soil_before"] + p["rain"] - p["runoff"] - p["evaporation"] - p["percolation"]
                ground = p["aquifer_before"] + p["percolation"] - p["outflow"] - regenerated / params.water_units_per_mm
                self.check(day, "soil", round(soil-p["soil"], 9), 0)
                self.check(day, "ground", round(ground-p["aquifer"], 9), 0)
                self.check(day, "soil state", env.soil_water_mm, p["soil"])
                self.check(day, "ground state", env.water_level_ratio, p["aquifer"]/params.aquifer_capacity_mm)
                self.end = p["soil"], p["aquifer"]
            elif kind == "vegetation_patch_initialized":
                self.plants[patch] += round(p["biomass"] * 1e6)
            elif kind == "vegetation_grown":
                growth = round(p["amount"] * 1e6)
                self.plants[patch] += growth
                self.plant_flows["growth"] += growth
            elif kind == "vegetation_litter_fallen":
                for item in ("litter_amount", "respiration_amount"):
                    loss = round(p[item] * 1e6)
                    self.plants[patch] -= loss
                    self.plant_flows[item] += loss
            elif kind == "vegetation_foraged":
                loss = round(p["granted"] * 1e6)
                edible.setdefault(patch, round(self.plants[patch] * world.config.wildlife_params.forage_seed_share))
                harvested[patch] += loss
                self.plants[patch] -= loss
                self.plant_flows["forage"] += loss
                eaten[patch, p["species_id"]] += loss
            elif kind == "vegetation_colonized":
                amount = round(p["amount"] * 1e6)
                self.plants[p["source_patch"]] -= amount
                self.plants[p["target_patch"]] += amount
                self.plant_flows["colonized"] += amount
            elif kind == "wildlife_population_initialized":
                self.adults[uid] += p["adults"]
                self.young[uid] += p["juveniles"]
                self.bird_flows["initial"] += p["adults"] + p["juveniles"]
                if p["activity_state"] == "absent":
                    self.absent.add(uid)
            elif kind == "wildlife_fed":
                self.plant_flows["unmet_demand"] += round((p["demand"]-p["granted"]) * 1e6)
                if not 0 <= p["granted"] <= p["requested"] <= p["demand"]:
                    self.errors.append([day, uid, "invalid ration"])
                eaten[patch, p["species_id"]] -= round(p["granted"] * 1e6)
            elif kind == "wildlife_born":
                self.young[uid] += p["count"]
                self.bird_flows["born"] += p["count"]
            elif kind == "wildlife_matured":
                self.adults[uid] += p["count"]
                self.young[uid] -= p["count"]
                self.bird_flows["matured"] += p["count"]
            elif kind == "wildlife_died":
                self.check(day, uid, p["count"], p["adults_dead"] + p["juveniles_dead"])
                self.adults[uid] -= p["adults_dead"]
                self.young[uid] -= p["juveniles_dead"]
                self.bird_flows[p["cause"]] += p["count"]
            elif kind == "wildlife_predated":
                self.check(day, p["prey_unit"], p["count"], p["adults_eaten"] + p["juveniles_eaten"])
                self.adults[p["prey_unit"]] -= p["adults_eaten"]
                self.young[p["prey_unit"]] -= p["juveniles_eaten"]
                self.bird_flows["predated"] += p["count"]
            elif kind == "wildlife_diffused":
                neighbor = p["to_patch"]
                self.check(day, uid, neighbor in world.state.environment.vegetation_patches[patch].neighbors, True)
                self.adults[uid] -= p["count"]
                self.adults[neighbor + ":" + p["species_id"]] += p["count"]
                self.bird_flows["internal"] += p["count"]
            elif kind == "wildlife_migrated":
                if p["direction"] == "out":
                    self.absent.add(uid)
                else:
                    self.absent.discard(uid)
                self.bird_flows[p["direction"]] += p["adults"] + p["juveniles"]
        if params and world.config.terrain:
            self.check(day, "balances", balances, 1)
        self.check(day, "sources", {k: v.current_stock for k, v in env.water_sources.items()}, self.sources.copy())
        for key, value in harvested.items():
            self.check(day, key, max(0, value-edible[key]), 0)
        for key, value in eaten.items():
            self.check(day, key, value, 0)
        for patch, plant in world.state.environment.vegetation_patches.items():
            self.check(day, patch, round(plant.biomass * 1e6), self.plants[patch])
        residents = Counter()
        for uid, pop in world.state.wildlife.populations.items():
            self.check(day, uid, [pop.adults, pop.juveniles, pop.activity_state.value == "absent"],
                       [self.adults[uid], self.young[uid], uid in self.absent])
            if uid not in self.absent:
                residents[pop.species_id] += pop.adults + pop.juveniles
        return dict(residents)

    def report(self):
        return dict(checks=self.checks, errors=self.errors, birds=self.bird_flows,
                    plants_kg={k: v / 1e6 for k, v in self.plant_flows.items()})
