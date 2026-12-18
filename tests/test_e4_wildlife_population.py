"""E4：鸟类聚合种群与行为（Wildlife 侧）专项测试。

覆盖：可行性（引导建单元、事件产生）、边界（非负、不越承载、能量域内）、
坏配置启动报错、渲染缺字段降级、回放一致、取食守恒、契约单向
（Environment 不 import Wildlife）。

运行时用自构造的最小 Seed：
- environment_seed 复用 ``test_p2_seed_loader._build_package``（合成栅格）；
- ecology_seed 自构造 5 鸟包（taxa/traits 含 role= 与 diet，与生产配置
  ``wildlife-params.yaml`` 的 species 键一一对应，通过契约校验）；
- wildlife_params 加载真实 5 鸟配置，仅覆盖 ``initial_density_per_ha``
  以保证合成小斑块也能引导出种群单元（不动配置文件）。
"""
from __future__ import annotations

import csv
import json
import random
import sqlite3
from pathlib import Path

import pytest

from vale.core.config_loader import LoadedConfig, load_config
from vale.core.event_log import EventLog
from vale.config.schema.ecology_seed import EcologySeedConfig
from vale.contracts.queries import EnvironmentQuery
from vale.domains.wildlife.state import ActivityState
from vale.observability.render import render_event
from vale.core.scheduler import run_tick
from vale.world.assembly import build_world, ecology_modules
from vale.world.replay import rebuild_state
from vale.world.xigu import XiguGenerationConfig, generate_xigu_town

# 复用 ecology seed 契约测试的包构造辅助（哈希、CSV 序列化、常量）。
from test_ecology_seed_contract import (  # noqa: E402
    FILE_FOR_TABLE,
    MANIFEST_NAME,
    PACKAGE_DIR_NAME,
    SQLITE_NAME,
    _csv_cell,
    _sha256,
)

SEED = 20261118

# 5 鸟：taxon_id 与 config/worlds/brookvale-town-001/wildlife-params.yaml 的
# species 键严格一一对应（catalog 启动校验）。taxa 必须含 role=，traits 必须
# 含 trait_name=diet，否则会被 BIRD_ROLES 过滤或 diet 缺失。
_E4_TABLES = {
    "taxa": (
        "CREATE TABLE taxa (taxon_id TEXT PRIMARY KEY, scientific_name TEXT NOT NULL, "
        "rank TEXT, quality_status TEXT, notes TEXT, common_name_zh TEXT)",
        [
            ("TX_3S7BL", "Lanius cristatus", "species", "accepted", "role=predator", "红尾伯劳"),
            ("TX_6NWKS", "Lanius tephronotus", "species", "accepted", "role=predator", "灰背伯劳"),
            ("TX_4DXY4", "Passer montanus", "species", "accepted", "role=herbivore", "麻雀"),
            ("TX_5XWBX", "Chloris sinica", "species", "accepted", "role=herbivore", "金翅雀"),
            ("TX_4FWMN", "Phasianus colchicus", "species", "accepted", "role=herbivore", "雉鸡"),
        ],
    ),
    "species_records": (
        "CREATE TABLE species_records (record_id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "taxon_id TEXT NOT NULL, latitude REAL, longitude REAL, evidence_grade TEXT, abundance_value REAL)",
        [(1, "TX_4DXY4", 35.9, 104.1, "B", 2.0)],
    ),
    "functional_groups": (
        "CREATE TABLE functional_groups (functional_group_id TEXT PRIMARY KEY, "
        "name TEXT NOT NULL, role TEXT, evidence_grade TEXT)",
        [("FG_PLANT_SEED", "植物种子与果实（聚合）", "producer", "C")],
    ),
    "traits": (
        "CREATE TABLE traits (trait_id TEXT PRIMARY KEY, taxon_id TEXT, "
        "trait_name TEXT NOT NULL, trait_value TEXT, value_num REAL)",
        [
            ("TR_3S7BL_diet", "TX_3S7BL", "diet", "carnivore", None),
            ("TR_6NWKS_diet", "TX_6NWKS", "diet", "carnivore", None),
            ("TR_4DXY4_diet", "TX_4DXY4", "diet", "omnivore", None),
            ("TR_5XWBX_diet", "TX_5XWBX", "diet", "granivore", None),
            ("TR_4FWMN_diet", "TX_4FWMN", "diet", "omnivore", None),
        ],
    ),
    "ecological_interactions": (
        "CREATE TABLE ecological_interactions (interaction_id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "source_taxon_id TEXT, object_group_id TEXT, interaction_type TEXT NOT NULL, "
        "evidence_grade TEXT, notes TEXT)",
        [(1, "TX_3S7BL", "FG_PLANT_SEED", "eats", "C", "fixture")],
    ),
    "habitat_associations": (
        "CREATE TABLE habitat_associations (association_id TEXT PRIMARY KEY, taxon_id TEXT, "
        "habitat_ref TEXT NOT NULL, habitat_share REAL, confidence TEXT)",
        [("HA_TX_3S7BL", "TX_3S7BL", "simulation_circle", 0.5, "low")],
    ),
    "initial_state": (
        "CREATE TABLE initial_state (state_id TEXT PRIMARY KEY, taxon_id TEXT, "
        "spatial_ref TEXT NOT NULL, quantity_value REAL, unknown_reason TEXT)",
        [("IS_circle_TX_4DXY4", "TX_4DXY4", "simulation_circle", None, "无本地实测")],
    ),
}


def _build_e4_ecology_seed(cache_root: Path) -> EcologySeedConfig:
    """在 cache_root 下构造自洽的 5 鸟 ecology seed 包，返回绑定 brookvale 的 config。"""
    package_dir = cache_root / PACKAGE_DIR_NAME
    package_dir.mkdir(parents=True, exist_ok=True)
    db_path = package_dir / SQLITE_NAME
    conn = sqlite3.connect(db_path)
    columns: dict[str, list[str]] = {}
    try:
        for table, (ddl, rows) in _E4_TABLES.items():
            conn.execute(ddl)
            placeholders = ",".join("?" for _ in rows[0])
            conn.executemany(f'INSERT INTO "{table}" VALUES ({placeholders})', rows)
            cur = conn.execute(f'SELECT * FROM "{table}"')
            columns[table] = [d[0] for d in cur.description]
        conn.commit()
    finally:
        conn.close()

    for table, (_, rows) in _E4_TABLES.items():
        shuffled = list(rows)
        random.Random(f"e4-csv-{table}").shuffle(shuffled)
        with (package_dir / FILE_FOR_TABLE[table]).open(
            "w", encoding="utf-8-sig", newline=""
        ) as f:
            w = csv.writer(f)
            w.writerow(columns[table])
            for row in shuffled:
                w.writerow([_csv_cell(v) for v in row])

    file_entries = []
    for table in _E4_TABLES:
        p = package_dir / FILE_FOR_TABLE[table]
        file_entries.append(
            {
                "file": FILE_FOR_TABLE[table],
                "table": table,
                "rows": len(_E4_TABLES[table][1]),
                "bytes": p.stat().st_size,
                "sha256": _sha256(p),
            }
        )
    sqlite_entry = {
        "file": SQLITE_NAME,
        "table": "*",
        "rows": None,
        "bytes": db_path.stat().st_size,
        "sha256": _sha256(db_path),
    }
    manifest = {
        "package": PACKAGE_DIR_NAME,
        "version": "1.0",
        "contract": "Ecology_Seed_v1_数据契约 v1.1",
        "schema_version": "xigu_ecology_schema_2026-11-26",
        "counts": {t: len(r[1]) for t, r in _E4_TABLES.items()},
        "files": [dict(e) for e in file_entries] + [dict(sqlite_entry)],
        "qc": {"verdict": "PASS"},
    }
    manifest_path = package_dir / MANIFEST_NAME
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return EcologySeedConfig(
        seed_id=PACKAGE_DIR_NAME,
        version="1.0",
        contract="Ecology_Seed_v1_数据契约 v1.1",
        schema_version="xigu_ecology_schema_2026-11-26",
        world_ref="brookvale-town-001",
        manifest={
            "file": MANIFEST_NAME,
            "bytes": manifest_path.stat().st_size,
            "sha256": _sha256(manifest_path),
        },
        source={
            "repository": "fixture",
            "revision": "0" * 40,
            "channel": "github-release",
            "release": "fixture",
            "license": "fixture",
        },
        location={"package_dir": PACKAGE_DIR_NAME},
        files=file_entries + [sqlite_entry],
        table_rows=dict(manifest["counts"]),
    )


@pytest.fixture
def e4_world(tmp_path, monkeypatch):
    """构造带 5 鸟种群模块的可运行 world（合成 env seed + 5 鸟 ecology seed）。"""
    from test_p2_seed_loader import _build_package as _build_env_package

    env_seed_cfg, cache_root = _build_env_package(tmp_path)
    monkeypatch.setenv("VALE_SEED_CACHE", str(cache_root))
    eco_seed_cfg = _build_e4_ecology_seed(cache_root)

    base = load_config("brookvale-town-001")
    # 合成栅格斑块极小（~0.09 ha）：放大 capacity_per_ha + 栖息适宜度全 1，
    # 并取适中初始密度（round(density*area)>=1），使引导初始值不越承载，
    # 从而可断言"成幼总数 ≤ 斑块承载"这一演化不变量。
    new_species = {
        sid: sp.model_copy(update={"capacity_per_ha": 1000.0})
        for sid, sp in base.wildlife_params.species.items()
    }
    wp = base.wildlife_params.model_copy(
        deep=True,
        update={
            "species": new_species,
            "initial_density_per_ha": {sid: 12.0 for sid in new_species},
            "habitat_suitability": {
                k: 1.0 for k in base.wildlife_params.habitat_suitability
            },
        },
    )
    # 放宽植被聚合到单像元（合成包只有零星像元）。
    veg = base.natural_params.vegetation
    agg = veg.aggregation.model_copy(update={"min_pixels": 1, "max_patches": 5})
    veg = veg.model_copy(deep=True, update={"aggregation": agg})
    params = base.natural_params.model_copy(update={"vegetation": veg})

    world_cfg = base.world.model_copy(
        update={"environment_seed": env_seed_cfg, "ecology_seed": eco_seed_cfg}
    )
    generated = generate_xigu_town(
        XiguGenerationConfig(seed=SEED), base_spatial=base.spatial
    )
    config = LoadedConfig(
        world=world_cfg,
        natural_params=params,
        spatial=base.spatial,
        agents=base.agents,
        terrain=generated.terrain,
        resources=generated.resources,
        wildlife_params=wp,
    )
    log = EventLog(":memory:")
    modules = ecology_modules(SEED, config)
    world = build_world(config, log, modules=modules)
    return world, log, config


def _events(log, etype: str) -> list[dict]:
    return [e["payload"] for e in log.all() if e["event_type"] == etype]


def _advance(world, n: int) -> None:
    for _ in range(n):
        run_tick(world)


# --------------------------------------------------------------------------- #
# 1. 可行性：引导建单元 + 关键事件产生
# --------------------------------------------------------------------------- #
def test_bootstrap_creates_population_units_and_events(e4_world):
    world, log, _ = e4_world
    _advance(world, 3)
    inits = _events(log, "wildlife_population_initialized")
    assert inits, "首 tick 应引导出鸟类种群单元"
    assert all("adults" in e and e["adults"] >= 1 for e in inits)
    # 5 个物种都应建单元（斑块数 ≥1 时每物种至少 1 单元）。
    species = {e["species_id"] for e in inits}
    assert species == {
        "TX_3S7BL", "TX_6NWKS", "TX_4DXY4", "TX_5XWBX", "TX_4FWMN"
    }, species
    # 摄食契约闭环：fed 与 vegetation_foraged 一一对应。
    assert _events(log, "wildlife_fed"), "应产生 wildlife_fed"
    assert _events(log, "wildlife_consumed"), "应产生 wildlife_consumed（能量消耗回放所需）"


# --------------------------------------------------------------------------- #
# 2. 边界：非负、不越承载、能量域内、活动态合法
# --------------------------------------------------------------------------- #
def test_population_state_invariants(e4_world):
    world, log, config = e4_world
    _advance(world, 15)
    pops = world.state.wildlife.populations
    assert pops
    cap = config.wildlife_params
    for pop in pops.values():
        assert pop.adults >= 0 and pop.juveniles >= 0
        assert 0.0 <= pop.energy_ratio <= 1.0
        assert 0.0 <= pop.age_progress < 1.0
        assert isinstance(pop.activity_state, ActivityState)
        # 不越承载（成幼总数 ≤ 斑块承载）。
        sp = cap.species[pop.species_id]
        area = EnvironmentQuery.patch_area_ha(world, pop.patch_id) or 0.0
        community = EnvironmentQuery.patch_community_type(world, pop.patch_id)
        suitability = cap.habitat_suitability.get(community, 0.0)
        limit = area * sp.capacity_per_ha * suitability
        assert pop.adults + pop.juveniles <= limit + 1e-6, (
            f"{pop.unit_id} 越承载：{pop.adults + pop.juveniles} > {limit}"
        )
    # 全局无 agent_error。
    assert not _events(log, "agent_error")


# --------------------------------------------------------------------------- #
# 3. 取食守恒：wildlife 请求量 == 植被被扣减量（单向契约）
# --------------------------------------------------------------------------- #
def test_competing_species_share_one_daily_forage_limit(e4_world):
    world, log, config = e4_world
    run_tick(world)
    module = next(m for m in world.modules if m.name == "wildlife_population")
    params = config.wildlife_params.model_copy(update={"forage_seed_share": 0.1})
    for patch in world.state.environment.vegetation_patches.values():
        patch.biomass = 0.01
    module._forage(world, params)
    by_patch = {}
    for event in log.by_type_at_tick("wildlife_fed", world.current_tick):
        p = event["payload"]
        by_patch.setdefault(p["patch_id"], []).append(p)
    assert any(len(group) >= 2 for group in by_patch.values())
    for group in by_patch.values():
        total = sum(p["demand"] for p in group)
        assert sum(p["granted"] for p in group) == pytest.approx(min(total, 0.001))
        for p in group:
            assert p["granted"] == pytest.approx(min(1, 0.001 / total) * p["demand"], abs=2e-6)


def test_forage_conservation(e4_world):
    world, log, _ = e4_world
    _advance(world, 10)
    fed_granted = sum(float(e.get("granted", 0)) for e in _events(log, "wildlife_fed"))
    foraged_granted = sum(
        float(e.get("granted", 0)) for e in _events(log, "vegetation_foraged")
    )
    assert fed_granted == pytest.approx(foraged_granted), (
        f"取食不守恒：fed={fed_granted} foraged={foraged_granted}"
    )
    # 植被存量不应被吃成负数。
    for e in _events(log, "vegetation_foraged"):
        assert float(e["stock_after"]) >= -1e-9


# --------------------------------------------------------------------------- #
# 4. 坏配置：species 键与 Seed 不一致 → 启动即报错（坏配置启动报错）
# --------------------------------------------------------------------------- #
def test_species_key_mismatch_fails_closed(tmp_path, monkeypatch):
    from test_p2_seed_loader import _build_package as _build_env_package

    env_seed_cfg, cache_root = _build_env_package(tmp_path)
    monkeypatch.setenv("VALE_SEED_CACHE", str(cache_root))
    eco_seed_cfg = _build_e4_ecology_seed(cache_root)
    base = load_config("brookvale-town-001")
    # 配置里多声明一个 Seed 不存在的物种键 → catalog 校验应拒绝。
    bad_species = dict(base.wildlife_params.species)
    bad_species["TX_GHOST"] = bad_species["TX_4DXY4"]
    bad_density = dict(base.wildlife_params.initial_density_per_ha)
    bad_density["TX_GHOST"] = 10.0
    wp = base.wildlife_params.model_copy(
        update={"species": bad_species, "initial_density_per_ha": bad_density}
    )
    world_cfg = base.world.model_copy(
        update={"environment_seed": env_seed_cfg, "ecology_seed": eco_seed_cfg}
    )
    generated = generate_xigu_town(
        XiguGenerationConfig(seed=SEED), base_spatial=base.spatial
    )
    config = LoadedConfig(
        world=world_cfg,
        natural_params=base.natural_params,
        spatial=base.spatial,
        agents=base.agents,
        terrain=generated.terrain,
        resources=generated.resources,
        wildlife_params=wp,
    )
    modules = ecology_modules(SEED, config)
    with pytest.raises(ValueError):
        build_world(config, EventLog(":memory:"), modules=modules)


# --------------------------------------------------------------------------- #
# 5. 渲染：10 类 wildlife 事件 + vegetation_foraged 不崩，缺字段降级
# --------------------------------------------------------------------------- #
_WILDLIFE_EVENT_TYPES = [
    "wildlife_population_initialized",
    "wildlife_born",
    "wildlife_died",
    "wildlife_fed",
    "wildlife_consumed",
    "wildlife_matured",
    "wildlife_predated",
    "wildlife_migrated",
    "wildlife_activity_changed",
    "wildlife_diffused",
    "vegetation_foraged",
]


@pytest.mark.parametrize("etype", _WILDLIFE_EVENT_TYPES)
def test_render_wildlife_events_degrade_gracefully(etype):
    # 空载荷：必须降级不崩。
    result = render_event({"event_type": etype, "tick": 1, "payload": {}})
    assert result.text and isinstance(result.text, str)
    # 完整载荷：正常渲染。
    sample = {
        "wildlife_population_initialized": {
            "unit_id": "p1:TX_4DXY4", "patch_id": "p1", "species_id": "TX_4DXY4",
            "adults": 3, "juveniles": 0,
        },
        "wildlife_born": {"unit_id": "p1:TX_4DXY4", "species_id": "TX_4DXY4", "count": 3},
        "wildlife_died": {
            "unit_id": "p1:TX_4DXY4", "species_id": "TX_4DXY4", "cause": "starvation", "count": 2,
        },
        "wildlife_fed": {"unit_id": "p1:TX_4DXY4", "species_id": "TX_4DXY4",
                         "granted": 0.002, "energy_after": 0.7},
        "wildlife_consumed": {"unit_id": "p1:TX_4DXY4", "species_id": "TX_4DXY4",
                              "energy_after": 0.6, "water_stress": False},
        "wildlife_matured": {"unit_id": "p1:TX_4DXY4", "species_id": "TX_4DXY4", "count": 1},
        "wildlife_predated": {"predator_unit": "p1:TX_3S7BL", "predator_species": "TX_3S7BL",
                              "prey_unit": "p1:TX_4DXY4", "prey_species": "TX_4DXY4",
                              "predator_energy_after": 0.8, "count": 1},
        "wildlife_migrated": {"unit_id": "p1:TX_3S7BL", "species_id": "TX_3S7BL",
                              "direction": "out", "season": "autumn", "activity_to": "absent",
                              "adults": 0, "juveniles": 0},
        "wildlife_activity_changed": {"unit_id": "p1:TX_3S7BL", "species_id": "TX_3S7BL",
                                      "from": "absent", "to": "active"},
        "wildlife_diffused": {"unit_id": "p1:TX_4DXY4", "species_id": "TX_4DXY4",
                              "to_patch": "p2", "count": 1, "source_adults_after": 2,
                              "target_adults_after": 1},
        "vegetation_foraged": {"patch_id": "p1", "species_id": "TX_4DXY4",
                               "granted": 0.002, "stock_after": 1.5, "cover": 0.4},
    }[etype]
    result = render_event({"event_type": etype, "tick": 1, "payload": sample})
    assert result.text and isinstance(result.text, str)
    assert not result.degraded  # 完整载荷不应降级


# --------------------------------------------------------------------------- #
# 6. 回放一致：rebuild_state 重建的 populations 与 live 逐字段对齐
# --------------------------------------------------------------------------- #
def test_replay_restores_population_state(e4_world):
    world, log, config = e4_world
    _advance(world, 12)
    live = {uid: p for uid, p in world.state.wildlife.populations.items()}
    assert live, "live 应有种群单元"

    result = rebuild_state(log.all(), config)
    replayed = result.state.wildlife.populations

    assert set(replayed) == set(live), (
        f"回放单元集不一致：live-only={set(live)-set(replayed)} "
        f"replay-only={set(replayed)-set(live)}"
    )
    for uid, lp in live.items():
        rp = replayed[uid]
        assert rp.patch_id == lp.patch_id
        assert rp.species_id == lp.species_id
        assert rp.adults == lp.adults, f"{uid} adults: live={lp.adults} replay={rp.adults}"
        assert rp.juveniles == lp.juveniles, f"{uid} juveniles 不一致"
        assert rp.activity_state == lp.activity_state, f"{uid} activity 不一致"
        # energy_ratio：fed/consumed/born/predated 均带 after 值，应精确回放。
        assert rp.energy_ratio == pytest.approx(lp.energy_ratio, abs=1e-6), (
            f"{uid} energy: live={lp.energy_ratio} replay={rp.energy_ratio}"
        )
        assert rp.cohorts == lp.cohorts
        assert rp.age_progress == lp.age_progress
        assert 0.0 <= rp.age_progress < 1.0


def test_overlapping_broods_do_not_mature_on_the_same_day(e4_world):
    world, log, config = e4_world
    _advance(world, 1)
    module = next(m for m in world.modules if m.name == "wildlife_population")
    pop = next(iter(world.state.wildlife.populations.values()))
    pop.cohorts = {60: 4, 90: 3}
    pop.juveniles = 7
    start = pop.adults
    pop.lose_young(1)
    world.current_tick = 60
    module._mature(world, config.wildlife_params)
    assert (pop.adults, pop.juveniles, pop.cohorts) == (start + 4, 2, {90: 2})
    world.current_tick = 90
    module._mature(world, config.wildlife_params)
    assert (pop.adults, pop.juveniles, pop.cohorts) == (start + 6, 0, {})
    assert [e["count"] for e in _events(log, "wildlife_matured")] == [4, 2]


# --------------------------------------------------------------------------- #
# 7. 契约单向：Environment 侧不得 import Wildlife（只读水位阈值，不读 wildlife 配置）
# --------------------------------------------------------------------------- #
def test_environment_does_not_import_wildlife():
    env_root = Path("src/vale/domains/environment")
    offenders = []
    for path in sorted(env_root.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for token in ("import vale.domains.wildlife", "from vale.domains.wildlife",
                      "import wildlife_params", "state.wildlife"):
            if token in text:
                offenders.append(f"{path.name}: 出现 '{token}'")
    assert not offenders, "Environment 侧违反单向契约（不得依赖 Wildlife）：\n" + "\n".join(
        offenders
    )
