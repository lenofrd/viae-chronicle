"""E4 鸟类种群参数 schema（02 文档 §7 数值键清单）。

数值白名单：所有数值均为 D 级假设首轮建议值（YAML 中标 [调参]），逐项待老板
拍板。结构（species_id、食性）来自 Seed，配置只提供数值。

启动期校验器负责配置内部一致性；**配置 species_id 与 Seed 5 鸟的一一对应**
在装配期由 ``world/ecology_seed.py`` 构建 catalog 时核对（schema 不依赖运行时
数据），缺失/多余启动即报错。
"""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

_SEASONS = {"spring", "summer", "autumn", "winter"}
_MIGRATION_OPS = {"in", "out"}


class SpeciesParams(BaseModel):
    """单物种数值参数（键 = species_id，对齐 Seed taxa 的 taxon_id）。"""

    intake_kg_per_day: float = Field(..., gt=0, description="成体日摄食需求（kg）")
    juvenile_intake_ratio: float = Field(
        ..., gt=0, le=1, description="幼体摄食占成体需求比例"
    )
    energy_per_kg: float = Field(..., gt=0, description="每 kg 食物转化的能量比增量（单只）")
    basal_loss_per_day: float = Field(..., gt=0, description="每日基础能量比损耗")
    maturity_ticks: int = Field(..., gt=0, description="幼体成熟所需连续 tick")
    starvation_ticks: int = Field(..., gt=0, description="能量归零后到死亡的连续 tick 阈值")
    # 繁殖
    breeding_seasons: list[str] = Field(..., min_length=1)
    breeding_energy_threshold: float = Field(..., ge=0, le=1)
    min_adults: int = Field(..., ge=1)
    offspring_per_brood: int = Field(..., ge=1)
    breeding_interval_ticks: int = Field(
        ..., ge=1, description="繁殖冷却 tick（实现补充键，抑制每 tick 产仔导致爆增）"
    )
    density_birth_decay: float = Field(
        ..., ge=0, le=1, description="接近承载时出生率衰减强度（0=不衰减）"
    )
    # 死亡
    mortality_rate_by_season: dict[str, float]
    juvenile_mortality_multiplier: float = Field(..., ge=1)
    # 栖息
    capacity_per_ha: float = Field(..., gt=0, description="每公顷适宜栖息地最大成体等量")
    # 迁徙（留鸟缺省无日历；迁徙鸟给出 season→in/out）
    migration_calendar: dict[str, str] | None = Field(
        default=None, description="季节 → 迁入(in)/迁出(out)"
    )
    migration_survival_ratio: float = Field(1.0, ge=0, le=1)


class PredationLink(BaseModel):
    """捕食链接（predator → prey），02 文档 §3.2 最小捕食：伯劳→雀类。"""

    predator: str
    prey: str
    max_prey_per_tick: int = Field(..., ge=1, description="每只捕食者每 tick 最多捕食数")
    energy_per_prey: float = Field(..., gt=0, description="每只猎物转化的捕食者能量比增量")


class WildlifeParams(BaseModel):
    """E4 鸟类种群参数根。"""

    species: dict[str, SpeciesParams] = Field(..., min_length=1, description="物种数值表（键=species_id）")
    habitat_suitability: dict[str, float] = Field(
        ..., description="群落类型 → 栖息适宜度 [0,1]（键对齐 vegetation.types）"
    )
    forage_seed_share: float = Field(
        ..., ge=0, le=1, description="植食鸟取食占斑块可食生物量的比例"
    )
    diffusion_energy_threshold: float = Field(
        ..., ge=0, le=1, description="能量比低于该阈值且承载有余邻斑时触发扩散"
    )
    diffusion_cap_ratio: float = Field(
        ..., ge=0, le=1, description="承载占用超过该比例触发扩散压力"
    )
    predation: list[PredationLink] = Field(default_factory=list)
    initial_density_per_ha: dict[str, float] = Field(
        ..., description="物种 → 初始只/ha（D 级假设，逐项拍板）"
    )
    initial_energy_ratio: float = Field(
        ..., ge=0, le=1, description="种群单元初始能量比（D 级假设）"
    )

    @model_validator(mode="after")
    def _check_consistency(self) -> "WildlifeParams":
        species_ids = set(self.species)
        for sid, sp in self.species.items():
            bad = set(sp.breeding_seasons) - _SEASONS
            if bad:
                raise ValueError(
                    f"wildlife species[{sid}].breeding_seasons 含非法季节：{sorted(bad)}"
                )
            bad = set(sp.mortality_rate_by_season) - _SEASONS
            if bad:
                raise ValueError(
                    f"wildlife species[{sid}].mortality_rate_by_season 含非法季节：{sorted(bad)}"
                )
            missing = _SEASONS - set(sp.mortality_rate_by_season)
            if missing:
                raise ValueError(
                    f"wildlife species[{sid}].mortality_rate_by_season 缺季节：{sorted(missing)}"
                )
            for s, r in sp.mortality_rate_by_season.items():
                if not (0 <= r <= 1):
                    raise ValueError(
                        f"wildlife species[{sid}].mortality_rate_by_season[{s}] 必须在 [0,1]"
                    )
            if sp.migration_calendar:
                bad = set(sp.migration_calendar) - _SEASONS
                if bad:
                    raise ValueError(
                        f"wildlife species[{sid}].migration_calendar 含非法季节：{sorted(bad)}"
                    )
                badv = set(sp.migration_calendar.values()) - _MIGRATION_OPS
                if badv:
                    raise ValueError(
                        f"wildlife species[{sid}].migration_calendar 值只允许 in/out：{sorted(badv)}"
                    )
        for ct, v in self.habitat_suitability.items():
            if not (0 <= v <= 1):
                raise ValueError(f"wildlife habitat_suitability[{ct}] 必须在 [0,1]")
        if set(self.initial_density_per_ha) != species_ids:
            missing = species_ids - set(self.initial_density_per_ha)
            extra = set(self.initial_density_per_ha) - species_ids
            raise ValueError(
                "wildlife initial_density_per_ha 键必须与 species 表一致："
                f"缺失={sorted(missing)} 多余={sorted(extra)}"
            )
        for sid, d in self.initial_density_per_ha.items():
            if d < 0:
                raise ValueError(f"wildlife initial_density_per_ha[{sid}] 不得为负")
        for link in self.predation:
            if link.predator not in species_ids:
                raise ValueError(f"wildlife predation 链接 predator={link.predator} 不在 species 表")
            if link.prey not in species_ids:
                raise ValueError(f"wildlife predation 链接 prey={link.prey} 不在 species 表")
            if link.predator == link.prey:
                raise ValueError(f"wildlife predation 链接 predator 与 prey 不得相同：{link.predator}")
        return self
