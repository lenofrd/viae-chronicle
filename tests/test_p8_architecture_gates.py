"""P8 架构最终验收门禁（任务书 §P8 十二条；P1 增补第 13 条）。

前六条静态架构扫描复用 ``test_architecture_boundaries`` 的扫描器与台账，
避免两套判定口径；第七条起补充运行时行为门禁。任何一条失败即架构未收口。
第 13 条为 P1（Kernel GridSpace）增补的内核域中立静态检查（ADR 011）。
"""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest

from vale.core.event_log import EventLog
from vale.core.scheduler import resolve_order, run_tick
from vale.core.world import World
from vale.world.assembly import build_world, full_modules

from test_architecture_boundaries import (
    CORE_DOMAIN_IMPORT_EXEMPTIONS,
    internal_import_edges,
    test_contracts_are_never_state_writers,
    test_human_modules_read_environment_through_query_only,
    test_import_direction_rules,
    test_no_untracked_cross_domain_writes,
    test_world_state_fields_have_declared_owner,
)
from test_p7_orchestration import (
    _xigu_config,
    test_entry_points_use_unified_assembly,
    test_replay_restores_all_three_domain_containers,
)

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


class _Module:
    """测试用最小模块：只有调度声明与空 step。"""

    def __init__(self, name: str, phase: int = 1, depends_on: tuple[str, ...] = ()) -> None:
        self.name = name
        self.phase = phase
        self.depends_on = list(depends_on)

    def step(self, world: World) -> None:
        return None


class _NoPhaseModule:
    name = "no_phase"
    depends_on: list[str] = []

    def step(self, world: World) -> None:
        return None


# ---------------------------------------------------------------------------
# 一、静态架构门禁（1–6）
# ---------------------------------------------------------------------------


def test_gate_01_state_fields_have_declared_owner() -> None:
    """1. 状态字段与领域所有者一致。"""
    test_world_state_fields_have_declared_owner()


def test_gate_02_untracked_cross_domain_writes_fail() -> None:
    """2. 未授权模块不能写入领域状态。"""
    test_no_untracked_cross_domain_writes()


def test_gate_03_contracts_never_write_state() -> None:
    """3. 契约层不能写状态。"""
    test_contracts_are_never_state_writers()


def test_gate_04_cross_domain_reads_go_through_queries() -> None:
    """4. 跨领域内部状态访问受到限制。"""
    test_human_modules_read_environment_through_query_only()


def test_gate_05_import_direction_is_correct() -> None:
    """5. 领域依赖方向正确。"""
    test_import_direction_rules()


def test_gate_06_internal_import_graph_has_no_cycle() -> None:
    """6. 领域内部不存在循环依赖。"""
    graph: dict[str, set[str]] = {}
    for importer, imported in internal_import_edges():
        if not (importer.startswith("domains.") and imported.startswith("domains.")):
            continue
        graph.setdefault(importer, set()).add(imported)
        graph.setdefault(imported, set())

    state: dict[str, int] = {}

    def visit(node: str) -> bool:
        state[node] = 1
        for nxt in graph.get(node, ()):
            if state.get(nxt) == 1:
                return True
            if state.get(nxt, 0) == 0 and visit(nxt):
                return True
        state[node] = 2
        return False

    cycles = sorted(node for node in graph if state.get(node, 0) == 0 and visit(node))
    assert cycles == [], f"领域内部存在循环依赖：{cycles}"


# ---------------------------------------------------------------------------
# 二、运行时行为门禁（7–12）
# ---------------------------------------------------------------------------


def test_gate_07_scheduler_fails_loudly() -> None:
    """7. Scheduler 对缺失依赖、重复名称和依赖环明确失败。"""
    with pytest.raises(ValueError, match="重复"):
        resolve_order([_Module("dup"), _Module("dup")])
    with pytest.raises(ValueError, match="未注册的模块 'ghost'"):
        resolve_order([_Module("needs_ghost", depends_on=("ghost",))])
    with pytest.raises(ValueError, match="依赖自身"):
        resolve_order([_Module("selfish", depends_on=("selfish",))])
    with pytest.raises(ValueError, match="依赖环"):
        resolve_order([_Module("a", depends_on=("b",)), _Module("b", depends_on=("a",))])
    with pytest.raises(ValueError, match="未声明 phase"):
        resolve_order([_NoPhaseModule()])

    world = World(world_id="dup", event_log=EventLog(":memory:"))
    world.register(_Module("same"))
    with pytest.raises(ValueError, match="模块名重复"):
        world.register(_Module("same"))


def test_gate_08_all_entry_points_use_unified_assembly() -> None:
    """8. 所有运行入口使用统一组装。"""
    test_entry_points_use_unified_assembly()


def test_gate_09_replay_is_complete_and_deterministic() -> None:
    """9. 事件 Replay 完整且确定。"""
    test_replay_restores_all_three_domain_containers()


def _run_and_dump(ticks: int, seed: int = 20261118) -> list[dict]:
    config = _xigu_config(seed)
    log = EventLog(":memory:")
    world = build_world(config, log, modules=full_modules(seed))
    for _ in range(ticks):
        run_tick(world)
    # created_at 是落盘墙钟时间，不属于模拟语义；比较调度与载荷。
    return [
        {key: value for key, value in event.items() if key != "created_at"}
        for event in log.all()
    ]


def test_gate_10_same_seed_baseline_is_reproducible() -> None:
    """10. 同种子迁移前后基线一致（当前以同种子运行逐事件等价为运行时代理）。"""
    first = _run_and_dump(ticks=3)
    second = _run_and_dump(ticks=3)
    assert first == second, "同种子、同 tick 数的事件流不一致"
    assert first, "基线运行没有产生事件"


def test_gate_11_config_and_docs_checks_are_real() -> None:
    """11. 配置和文档检查脚本真实有效（脚本自身退出码 0 才算有效）。"""
    for name in ("check_schemas.py", "check_docs_config.py"):
        path = ROOT / "scripts" / name
        spec = importlib.util.spec_from_file_location(f"gate_{path.stem}", path)
        assert spec and spec.loader, f"无法加载 {name}"
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        assert module.main() == 0, f"{name} 检查未通过"


def test_gate_12_no_legacy_modules_imports() -> None:
    """12. 不存在旧 ``modules.*`` 生产导入和兼容层。"""
    legacy_dir = SRC / "vale" / "modules"
    legacy_sources = sorted(legacy_dir.rglob("*.py")) if legacy_dir.exists() else []
    assert legacy_sources == [], f"旧兼容层源码仍然存在：{legacy_sources}"
    offenders: list[str] = []
    for pattern in ("src/vale/**/*.py", "tests/**/*.py", "scripts/*.py", "viz/**/*.py"):
        for path in ROOT.glob(pattern):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    if module == "modules" or module.startswith(("modules.", "vale.modules")):
                        offenders.append(f"{path.relative_to(ROOT)}: from {module}")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "modules" or alias.name.startswith(
                            ("modules.", "vale.modules")
                        ):
                            offenders.append(f"{path.relative_to(ROOT)}: import {alias.name}")
    assert offenders == [], "发现旧 modules.* 导入：\n" + "\n".join(offenders)


# ---------------------------------------------------------------------------
# 三、P1 增补门禁（13）：内核域中立（ADR 011 · GridSpace 验收口径）
# ---------------------------------------------------------------------------


def test_gate_13_core_kernel_is_domain_neutral() -> None:
    """13. 内核域中立：core 无 domains/ 导入、无 Xigu 仓库/文件依赖、无环境变量语义。"""
    # (a) 导入方向：core 不得导入领域层（组合根 core.state 豁免沿用既有台账）。
    for importer, imported in internal_import_edges():
        if importer.startswith("core.") and imported.startswith("domains."):
            if importer not in CORE_DOMAIN_IMPORT_EXEMPTIONS:
                raise AssertionError(f"core 模块导入领域层：{importer} -> {imported}")

    # (b) 源文本：无 Xigu 仓库/文件依赖、无环境变量语义。
    offenders: list[str] = []
    for path in sorted((SRC / "vale" / "core").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        lowered = text.lower()
        for token in ("xigu", "seed-cache", "vale_seed_cache"):
            if token in lowered:
                offenders.append(f"{path.relative_to(ROOT)}: 含 {token!r}（Xigu 仓库/文件依赖）")
        for token in ("os.environ", "getenv", "environ["):
            if token in text:
                offenders.append(f"{path.relative_to(ROOT)}: 含 {token!r}（环境变量语义）")
    assert offenders == [], "内核域中立被破坏：\n" + "\n".join(offenders)


# ---------------------------------------------------------------------------
# 四、E2 增补门禁（14）：LOD 内核只维护档位表
# ---------------------------------------------------------------------------


def test_gate_14_lod_kernel_does_not_touch_domain_state() -> None:
    """14. LOD 内核不得写领域状态树、不得依赖配置/领域层（档位表旁挂 ReplayEngine）。"""
    path = SRC / "vale" / "core" / "lod.py"
    text = path.read_text(encoding="utf-8")
    for token in ("state.environment", "state.human", "state.wildlife", "state.pools"):
        assert token not in text, f"LOD 内核触碰领域状态：{token}"
    for token in ("vale.config", "vale.domains", "finalize("):
        assert token not in text, f"LOD 内核越界依赖：{token}"


# ---------------------------------------------------------------------------
# 五、E3 增补门禁（15）：ecology profile 零 society 导入（ADR 010 §2.4）
# ---------------------------------------------------------------------------


def test_gate_15_ecology_profile_has_no_society_import() -> None:
    """15. ``ecology_modules`` 模块闭包（含传递）不得导入 ``vale.domains.society``。

    组合根 ``core.state``（WorldState = 三域容器拼装）按 gate 13 既有豁免
    视为叶节点，不展开；其余任何路径出现 society 导入即失败。
    """
    from vale.world.assembly import ecology_modules

    modules = ecology_modules(20261118)
    names = {module.name for module in modules}
    assert names == {"climate", "ecology", "wildlife"}, (
        f"无 vegetation 配置时 ecology profile 应为 Climate+Ecology+Wildlife，实际 {names}"
    )

    roots = {
        "domains.environment.climate",
        "domains.environment.resources",
        "domains.wildlife.wildlife",
        "domains.environment.vegetation",
    }
    graph: dict[str, set[str]] = {}
    for importer, imported in internal_import_edges():
        graph.setdefault(importer, set()).add(imported)

    seen: set[str] = set(roots)
    stack = list(roots)
    while stack:
        node = stack.pop()
        if node in CORE_DOMAIN_IMPORT_EXEMPTIONS:  # 组合根豁免：叶节点，不展开
            continue
        for nxt in graph.get(node, ()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    offenders = sorted(module for module in seen if module.startswith("domains.society"))
    assert offenders == [], f"ecology profile 导入闭包含 society 模块：{offenders}"


# ---------------------------------------------------------------------------
# 六、E4 增补门禁（16）：Environment ↔ Wildlife 互不直访对方状态（只经 contracts）
# ---------------------------------------------------------------------------


def _state_container_accesses(path: Path, container: str) -> set[str]:
    """文件里 ``<...>.state.<container>.<field>`` 形式的字段集合（读或写）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    fields: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        owner = node.value
        if isinstance(owner, ast.Attribute) and owner.attr == container:
            grand = owner.value
            if isinstance(grand, ast.Attribute) and grand.attr == "state":
                fields.add(node.attr)
    return fields


def test_gate_16_environment_wildlife_isolate_state_access() -> None:
    """16. Environment 与 Wildlife 互不直访对方领域状态（须经 contracts）。

    Wildlife 读环境只能经 ``EnvironmentQuery``，写植被只能经 ``ForageImpact``；
    Environment 不得读取或写入 ``state.wildlife``。静态扫描两域源码，出现
    ``<...>.state.<对方域>.<field>`` 即失败（投影写本域状态不计入）。
    """
    domains = SRC / "vale" / "domains"
    offenders: list[str] = []
    for path in sorted((domains / "wildlife").glob("*.py")):
        for field in _state_container_accesses(path, "environment"):
            offenders.append(f"wildlife/{path.name} -> state.environment.{field}")
    for path in sorted((domains / "environment").glob("*.py")):
        for field in _state_container_accesses(path, "wildlife"):
            offenders.append(f"environment/{path.name} -> state.wildlife.{field}")
    assert not offenders, (
        "跨域直访对方领域状态（改用 EnvironmentQuery / ForageImpact 等契约）：\n"
        + "\n".join(offenders)
    )
