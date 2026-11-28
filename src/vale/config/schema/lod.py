"""LOD 配置 Schema（E2；规范见 docs/design/systems/kernel/lod/00-overview.md §6/§9）。

配置只描述「哪个主体用哪档」，不描述「粗档怎么算」——后者是各域自身规则。
缺省（world.yaml 无 ``lod`` 节）= 不注册内核 LOD 模块，既有事件流零变化。

坏配置一律加载即报错：未知 policy、非法档位、主体标识不是 ``domain:subject_id``、
uniform 下带 assignments、同一主体重复指派。
"""
from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class LodTier(str, Enum):
    FINE = "fine"
    NORMAL = "normal"
    COARSE = "coarse"


def _parse_subject(spec: str) -> str:
    """校验主体标识 ``domain:subject_id``（与 core.lod.SubjectRef.parse 同口径）。"""
    if not isinstance(spec, str) or ":" not in spec:
        raise ValueError(f"主体标识必须是 'domain:subject_id'，实际为 {spec!r}")
    domain, subject_id = spec.split(":", 1)
    if not domain.strip() or not subject_id.strip():
        raise ValueError(f"主体标识段不得为空，实际为 {spec!r}")
    return f"{domain.strip()}:{subject_id.strip()}"


class LodAssignment(BaseModel):
    """一组主体 + 档位。"""

    model_config = ConfigDict(extra="forbid")

    subjects: list[str] = Field(min_length=1)
    tier: LodTier

    @field_validator("subjects")
    @classmethod
    def _check_subjects(cls, values: list[str]) -> list[str]:
        return [_parse_subject(spec) for spec in values]


class LodConfig(BaseModel):
    """世界配置的可选 ``lod`` 节。"""

    model_config = ConfigDict(extra="forbid")

    policy: Literal["uniform", "manual"] = "uniform"
    default_tier: LodTier = LodTier.NORMAL
    assignments: list[LodAssignment] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_policy_shape(self) -> "LodConfig":
        if self.policy == "uniform" and self.assignments:
            raise ValueError("policy=uniform 不得配置 assignments（一律同档）")
        seen: set[str] = set()
        for assignment in self.assignments:
            for subject in assignment.subjects:
                if subject in seen:
                    raise ValueError(f"主体 {subject} 在 assignments 中重复指派")
                seen.add(subject)
        return self
