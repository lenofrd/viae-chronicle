"""动物领域状态（ADR 009 §2.2B）：鱼/猎物存量池 + 鸟类聚合种群容器。

资源类型归属 ``WILDLIFE_RESOURCE_TYPES`` 是跨领域共享定义，位于 ``core.pools``。
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field

from vale.core.pools import ResourcePoolState


class ActivityState(str, Enum):
    """种群单元活动状态（E4，02 文档 §3.1）。

    迁徙期个体离开模拟范围（absent）不摄食；繁殖季进入 breeding；其余为 active。
    状态迁移写 ``wildlife_activity_changed`` 事件。
    """

    ACTIVE = "active"
    BREEDING = "breeding"
    MIGRATING = "migrating"
    ABSENT = "absent"


class BirdPopulationState(BaseModel):
    """鸟类聚合种群单元状态（E4，02 文档 §3.1）。

    单元 = 植被斑块 × 物种；不建逐个体，用成体/幼体两桶 + 成熟进度表达年龄
    结构（ADR 010 §2.3 最小可表达形式）。能量比为单元平均储备，摄食补、消耗扣；
    阈值触发繁殖/死亡。唯一所有者 ``domains.wildlife.population``。
    """

    unit_id: str
    patch_id: str
    species_id: str
    adults: int = Field(..., ge=0)
    juveniles: int = Field(..., ge=0)
    age_progress: float = Field(0.0, ge=0, le=1)
    energy_ratio: float = Field(..., ge=0, le=1)
    activity_state: ActivityState = ActivityState.ACTIVE
    last_change_tick: int = 0


class WildlifeState(BaseModel):
    """动物领域状态容器（ADR 009 §2.2B）。

    - ``pools``：鱼/猎物存量池（P4，2026-11-21 裁决），所有者
      ``domains.wildlife.wildlife``；
    - ``populations``：E4 鸟类聚合种群（斑块 × 物种），所有者
      ``domains.wildlife.population``；与池并存不合并、互不直写（ADR 010 §2.3）。
    """

    pools: dict[str, ResourcePoolState] = Field(default_factory=dict)
    populations: dict[str, BirdPopulationState] = Field(default_factory=dict)
