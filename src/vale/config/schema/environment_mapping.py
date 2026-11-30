"""Environment 映射配置 Schema（P3 第二轮；规范见 environment/01 §10）。

老板 2026-11-28 裁决：P3 后续方向 = 节点↔Cell **显式登记式绑定**，不用换算公式
猜测；缺省（world.yaml 无 ``environment_mapping`` 节）= 不登记映射，行为与
P3 首轮一致。

坏配置加载即报错：未知键、同节点重复登记、坐标非数。
坐标口径为 **Albers 等积投影地图坐标（米）**，不是本地 64×40 过程网格坐标。
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class NodeCellBinding(BaseModel):
    """单个空间节点 → Albers 坐标（装配时定位为唯一像元）。"""

    model_config = ConfigDict(extra="forbid")

    node: str = Field(min_length=1)
    x: float
    y: float

    @field_validator("x", "y")
    @classmethod
    def _finite(cls, value: float) -> float:
        if not isinstance(value, (int, float)) or value != value or value in (
            float("inf"), float("-inf"),
        ):
            raise ValueError(f"坐标必须是有限数，实际为 {value!r}")
        return float(value)


class EnvironmentMappingConfig(BaseModel):
    """世界配置的可选 ``environment_mapping`` 节。"""

    model_config = ConfigDict(extra="forbid")

    nodes: list[NodeCellBinding] = Field(min_length=1)

    @model_validator(mode="after")
    def _no_duplicate_node(self) -> "EnvironmentMappingConfig":
        seen: set[str] = set()
        for item in self.nodes:
            if item.node in seen:
                raise ValueError(f"节点 {item.node!r} 在 environment_mapping 中重复登记")
            seen.add(item.node)
        return self
