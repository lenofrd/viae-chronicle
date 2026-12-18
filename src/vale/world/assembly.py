"""统一世界组装入口（P7 — World Orchestration）。

运行入口（``scripts/run_xigu.py``、``vale/cli.py``、``viz/sim_worker.py``）不得各自
维护业务模块注册清单：清单只在这里按 profile 声明，入口只选择 profile 并调用
``build_world``。场景差异体现在「世界生成 + 初始配置 + profile」，不复制运行内核。

调度声明（``phase`` / ``depends_on``）在这里一次性校验：缺失依赖、重复模块名、
依赖环、缺少 phase 都在组装阶段失败，不等首个 tick。
"""
from __future__ import annotations

import random

from vale.core.event_log import EventLog
from vale.core.lod import DetailTier, LodManager, LodModule, ManualPolicy, SubjectRef, UniformPolicy
from vale.core.scheduler import resolve_order
from vale.core.world import Module, World
from vale.domains.environment.climate import ClimateModule
from vale.domains.environment.resources import EcologyModule
from vale.domains.society.agents import AgentModule
from vale.domains.society.economy import TenancyEconomyModule
from vale.domains.wildlife.wildlife import WildlifeModule
from vale.world.scenarios.xigu.events import XiguEventsModule

# 各 profile 的随机性契约：同一 seed 必须产生一致事件流。
# CLI 基础聚落 profile 的稳定默认种子（可用 --seed 覆盖）。
DEFAULT_SEED = 20261118


def full_modules(seed: int, config=None) -> list[Module]:
    """完整世界：自然 → 生态 → 动物 → 人文 → 场景冲击（溪谷镇长期模拟口径）。

    同一 seed 必须产生一致的运行结果（P7 验收）：气候与人物各自使用独立的
    seeded Random，场景冲击直接接收 seed；不再依赖系统熵播种的故事流。
    """
    return [
        *ecology_modules(seed, config),
        AgentModule(rng=random.Random(seed * 7 + 13), health_seed=seed),
        TenancyEconomyModule(),
        XiguEventsModule(seed=seed),
    ]


def base_town_modules(seed: int = DEFAULT_SEED) -> list[Module]:
    """基础聚落：气候 + 生态 + 人物（CLI 静态世界口径）。

    与 ``full_modules`` 相同的随机性契约：气候与人物各自使用独立的 seeded
    Random，同 seed 产生一致事件流；默认种子见 ``DEFAULT_SEED``。
    """
    return [
        ClimateModule(rng=random.Random(seed)),
        EcologyModule(),
        AgentModule(rng=random.Random(seed * 7 + 13), health_seed=seed),
    ]


def viz_modules(seed: int) -> list[Module]:
    """可视化轻量档案：气候 + 生态 + 人物，两条独立随机流。

    此前可视化只注册气候与人物，`agents` 声明的 `ecology` 依赖被旧调度器静默忽略；
    P7 起依赖必须满足，故补上生态模块（可视化里的资源再生/采集随之生效）。
    """
    return [
        ClimateModule(rng=random.Random(seed)),
        EcologyModule(),
        AgentModule(rng=random.Random(seed * 7 + 13), health_seed=seed),
    ]


def ecology_modules(seed: int, config=None) -> list[Module]:
    """生态独立运行档案（E3，02 文档 §2）：零 society 注册与导入（ADR 010 §2.4）。

    模块清单 Climate → Ecology → Wildlife →（可选）Vegetation →（可选）
    WildlifePopulation；调度顺序由 phase 声明决定（NATURAL 1 → ECOLOGY 2 →
    WILDLIFE 3），不新开 phase。植被模块按 ``natural_params.vegetation`` 注册；
    种群模块按 ``wildlife_params`` 注册（缺 wildlife-params.yaml 即不注册，
    退化形态缺省能跑）；鱼/猎物池 WildlifeModule 与种群并存不合并（ADR 010 §2.3）。
    气候随机走独立 seeded Random（与 full/base_town 同一契约：同 seed 一致事件流）。
    """
    modules: list[Module] = [
        ClimateModule(rng=random.Random(seed)),
        EcologyModule(),
        WildlifeModule(),
    ]
    natural_params = getattr(getattr(config, "natural_params", None), "vegetation", None)
    if natural_params is not None:
        from vale.domains.environment.vegetation import VegetationModule

        modules.append(VegetationModule())
    wildlife_params = getattr(config, "wildlife_params", None)
    if wildlife_params is not None:
        from vale.domains.wildlife.population import WildlifePopulationModule

        modules.append(WildlifePopulationModule())
    return modules


def lod_module(config) -> Module | None:
    """按配置构造 LOD 内核模块（E2）；无 ``lod`` 节返回 None（既有行为零变化）。"""
    lod = getattr(getattr(config, "world", None), "lod", None)
    if lod is None:
        return None
    default_tier = DetailTier(lod.default_tier.value)
    if lod.policy == "manual":
        assignments = {
            SubjectRef.parse(subject): DetailTier(assignment.tier.value)
            for assignment in lod.assignments
            for subject in assignment.subjects
        }
        policy = ManualPolicy(assignments=assignments, default_tier=default_tier)
    else:
        policy = UniformPolicy(default_tier=default_tier)
    return LodModule(LodManager(policy))


def build_world(config, event_log: EventLog, *, modules: list[Module]) -> World:
    """组装 World：建容器、注册模块，并在返回前校验调度声明。"""
    world = World(
        world_id=config.world.world_id,
        event_log=event_log,
        start_tick=config.world.start_tick,
        config=config,
    )
    for module in modules:
        world.register(module)
    # E2：LOD 是内核能力，按配置存在与否装配，profile 清单不感知。
    extra = lod_module(config)
    if extra is not None:
        world.register(extra)
    # P3：Environment Seed 静态场接线（延迟加载壳；GDAL 依赖仅在首次查询时进入，
    # 无 environment_seed 节的世界不创建）。领域经 EnvironmentQuery 只读访问。
    world_cfg = getattr(config, "world", None)
    seed = getattr(world_cfg, "environment_seed", None) if world_cfg is not None else None
    if seed is not None:
        from vale.world.seed_loader import LazyEnvironmentSeed

        world.environment_seed_source = LazyEnvironmentSeed(config.world.world_id, seed)
    # P3 第二轮：节点↔Cell 显式登记（纯配置，不读数据；缺省不登记）。
    from vale.world.seed_mapping import build_environment_mapping

    build_environment_mapping(config, world)
    # E3（02 文档 §5.2）：植被斑块目录装配期一次性转换（结构来自 Seed + 数值白名单）。
    # 仅当注册了植被模块且配置了 vegetation 参数时接线；此后 Environment 独立演化，
    # Seed 不再参与状态。缺 seed 配置或转换失败均在此失败关闭（启动即报错）。
    if any(getattr(module, "name", None) == "vegetation" for module in modules):
        vegetation_params = getattr(
            getattr(config, "natural_params", None), "vegetation", None
        )
        if vegetation_params is None:
            raise ValueError(
                "已注册 vegetation 模块但 natural_params 缺少 vegetation 节（坏配置，启动即报错）"
            )
        if seed is None:
            raise ValueError(
                "vegetation 模块需要 environment_seed 配置（初始状态来源 A：结构来自 Seed）"
            )
        from vale.world.vegetation_seed import build_vegetation_catalog

        world.vegetation_catalog = build_vegetation_catalog(
            world.environment_seed_source.get(), vegetation_params
        )
    # E4（02 文档 §5）：鸟类物种目录装配期一次性转换（Seed 5 鸟 + traits.diet）。
    # 仅当注册了种群模块时接线；核对配置 species 与 Seed 一一对应，不符启动即报错。
    if any(getattr(module, "name", None) == "wildlife_population" for module in modules):
        wildlife_params = getattr(config, "wildlife_params", None)
        if wildlife_params is None:
            raise ValueError(
                "已注册 wildlife_population 模块但缺少 wildlife-params.yaml（坏配置，启动即报错）"
            )
        ecology_seed_cfg = (
            getattr(world_cfg, "ecology_seed", None) if world_cfg is not None else None
        )
        if ecology_seed_cfg is None:
            raise ValueError(
                "wildlife_population 模块需要 ecology_seed 配置（初始状态来源：结构来自 Seed）"
            )
        from vale.world.ecology_seed import build_wildlife_species_catalog

        world.wildlife_species_catalog = build_wildlife_species_catalog(
            config.world.world_id, ecology_seed_cfg, wildlife_params
        )
    # World 默认严格：此处显式校验缺依赖/重名/依赖环/缺 phase，不等首个 tick。
    resolve_order(world.modules)
    return world
