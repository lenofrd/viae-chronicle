"""SpatialNode ↔ Grid Cell 显式登记（P3 第二轮；装配边界，域中立之外）。

老板 2026-11-28 裁决：P3 后续方向选「节点↔Cell 显式映射」，采用登记式绑定
而非换算公式——本地 64×40 过程网格是合成拓扑，与 Albers 668×666 实景网格
不存在可推导的几何关系，映射参数必须显式给出。

口径：

- 坐标 = Albers 等积投影地图坐标（米），由 ``world.yaml`` 的
  ``environment_mapping.nodes`` 显式登记；缺省不登记（零影响）。
- 装配期只校验「节点已登记于 spatial-units」与「坐标在网格界内」，
  不读取栅格数据（Mask 一致性由查询层判定：Mask 外的绑定可存在，
  但 ``EnvironmentQuery`` 返回 ``None``）。
- 绑定结果挂 ``world.grid_binding``（``GridBinding``，单像元/节点），
  不写 ``WorldState``、不产生节点/边/可达性。
"""
from __future__ import annotations

from vale.core.grid_space import GridBinding, GridSpace
from vale.world.seed_loader import grid_spec_from_seed


def build_environment_mapping(config, world) -> GridBinding | None:
    """按配置登记节点→像元；无 ``environment_mapping`` 节返回 ``None``。"""
    mapping = getattr(getattr(config, "world", None), "environment_mapping", None)
    if mapping is None:
        return None

    seed = getattr(config.world, "environment_seed", None)
    if seed is None:
        raise ValueError(
            "environment_mapping 需要 environment_seed 提供网格定义（冻结契约缺失）"
        )
    spatial = getattr(config, "spatial", None)
    if spatial is None:
        raise ValueError("environment_mapping 需要 spatial-units 节点表校验节点身份")

    grid = GridSpace(grid_spec_from_seed(seed))
    known_nodes = {node.id for node in spatial.nodes}
    binding = GridBinding(grid)
    for item in mapping.nodes:
        if item.node not in known_nodes:
            raise ValueError(
                f"environment_mapping 引用了未在 spatial-units 登记的节点 {item.node!r}"
            )
        cell = grid.locate(item.x, item.y)
        if cell is None:
            raise ValueError(
                f"节点 {item.node!r} 的坐标 ({item.x}, {item.y}) 在网格外："
                f"映射必须落在冻结网格内（不静默夹取）"
            )
        binding.bind(item.node, [cell])
    world.grid_binding = binding
    return binding
