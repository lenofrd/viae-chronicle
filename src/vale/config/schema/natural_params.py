"""自然环境参数的 Pydantic Schema。

通用机制：定义气候/水文的初始状态结构与演化参数结构。
演化参数（概率 / 阈值 / 速率）由具体地点提供，本 Schema 允许缺省（Optional）。
缺失值必须由用户在 locations 文档中补充，严禁臆造。
"""
from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, model_validator


class Season(str, Enum):
    SPRING = "spring"
    SUMMER = "summer"
    AUTUMN = "autumn"
    WINTER = "winter"


class DroughtState(str, Enum):
    NONE = "none"
    WATCH = "watch"
    WARNING = "warning"
    CRISIS = "crisis"


class FloodState(str, Enum):
    NONE = "none"
    WATCH = "watch"
    WARNING = "warning"
    CRISIS = "crisis"


class WeatherType(str, Enum):
    SUNNY = "sunny"
    CLOUDY = "cloudy"
    LIGHT_RAIN = "light_rain"
    MODERATE_RAIN = "moderate_rain"
    HEAVY_RAIN = "heavy_rain"
    OTHER = "other"


# --------------------------------------------------------------------------
# 演化参数（全部为地点参数占位，可为 null）
# --------------------------------------------------------------------------
class SeasonParams(BaseModel):
    length_ticks: Optional[int] = Field(None, ge=1, description="季节长度（Tick）")
    base_temperature_c: Optional[float] = None
    base_humidity_pct: Optional[float] = Field(None, ge=0, le=100)
    precipitation_prob: Optional[float] = Field(None, ge=0, le=1)
    precipitation_intensity_mm: Optional[float] = Field(None, ge=0)
    base_wind_level: Optional[float] = None
    trend_anchor: Optional[str] = None  # dry / wet / stable
    # 004 裁决：每日工作窗 TU 随季节（1 TU = 1 工作小时；夜间睡眠不占 TU）。
    # 溪谷镇：春 10 / 夏 9（午热）/ 秋 10 / 冬 6。[调参]
    work_window_tu: float = Field(10.0, ge=1, description="该季节每日工作窗（TU）")


class DroughtParams(BaseModel):
    no_rain_threshold_ticks: Optional[int] = Field(None, ge=1)
    watch_threshold: Optional[float] = None
    warning_threshold: Optional[float] = None
    crisis_threshold: Optional[float] = None
    recovery_rate: Optional[float] = None
    max_accumulation: Optional[float] = None


class FloodParams(BaseModel):
    heavy_rain_threshold_mm: Optional[float] = None
    watch_threshold: Optional[float] = None
    warning_threshold: Optional[float] = None
    crisis_threshold: Optional[float] = None
    linger_ticks: Optional[int] = Field(None, ge=0)


class GlobalConstraints(BaseModel):
    max_temp_delta_per_tick: Optional[float] = Field(None, ge=0)
    max_humidity_delta_per_tick: Optional[float] = Field(None, ge=0)


class ClimateEvolutionParams(BaseModel):
    seasons: dict[str, SeasonParams] = Field(default_factory=dict)
    drought: DroughtParams = Field(default_factory=DroughtParams)
    flood: FloodParams = Field(default_factory=FloodParams)
    global_constraints: GlobalConstraints = Field(default_factory=GlobalConstraints)
    transition_length_ticks: Optional[int] = Field(None, ge=0)
    max_delta_per_tick: Optional[dict[str, float]] = None
    weather_trend_window: Optional[int] = Field(None, ge=1)


# --------------------------------------------------------------------------
# 初始状态
# --------------------------------------------------------------------------
class ClimateInitialState(BaseModel):
    """开局气候状态。数值来源：locations/brookvale-town/05-setup/01-initial-state.md。
    文档未给出的数值留空（null），待用户补充，不臆造。"""
    start_tick: int = Field(..., ge=0)
    season: Season
    season_progress: Optional[float] = Field(None, ge=0, le=1)
    current_weather: Optional[WeatherType] = None
    temperature_c: Optional[float] = None
    precipitation_mm: Optional[float] = Field(None, ge=0)
    humidity_pct: Optional[float] = Field(None, ge=0, le=100)
    wind_level: Optional[float] = None
    drought_state: DroughtState = DroughtState.NONE
    drought_accumulation: Optional[float] = Field(None, ge=0)
    flood_state: FloodState = FloodState.NONE
    flood_accumulation: Optional[float] = Field(None, ge=0)
    days_no_soaking_rain: Optional[int] = Field(None, ge=0)
    weather_trend: list[WeatherType] = Field(default_factory=list)


class HydrologyInitialState(BaseModel):
    """开局水文状态（引用 05-setup 文档）。"""
    water_level_ratio: Optional[float] = Field(
        None, ge=0, description="相对基准水位的比例，1.0 = 基准"
    )
    irrigation_gear: Optional[str] = None


class IrrigationGear(str, Enum):
    """灌溉条件四档（004 §2.7）：充足 / 偏少 / 缺水 / 断水。"""
    ABUNDANT = "abundant"
    LOW = "low"
    SCARCE = "scarce"
    DRY = "dry"


class CatchmentParams(BaseModel):
    """生成地形的流域水账。深度单位为 mm，通量按日计算。"""

    soil_capacity_mm: float = Field(gt=0)
    aquifer_capacity_mm: float = Field(gt=0)
    field_capacity_fraction: float = Field(gt=0, le=1)
    evaporation_mm: float = Field(ge=0)
    drainage_fraction: float = Field(ge=0, le=1)
    baseflow_fraction: float = Field(ge=0, le=1)
    water_units_per_mm: float = Field(gt=0)


class HydrologyEvolutionParams(BaseModel):
    """单点水位演化与灌溉档派生（确定性、无随机）。

    机制：有效降水日按 ``recharge_per_mm × precipitation_mm × (1 − 水位)`` 抬升（到满水位的
    剩余空间越少补水越慢，避免常年封顶 1.0），无有效降水日按 ``dry_loss_per_day`` 下降，
    夹紧 0–1；灌溉档由水位按 ``gear_thresholds``（降序下界）派生。所有数值为地点 [调参]。
    """

    catchment: Optional[CatchmentParams] = None
    recharge_per_mm: float = Field(
        0.002, ge=0, description="有效降水补水系数（按剩余水位空间 × mm 折算）"
    )
    soak_threshold_mm: float = Field(5.0, ge=0, description="有效降水阈值（mm）；低于此值按无雨日计")
    dry_loss_per_day: float = Field(0.004, ge=0, description="无有效降水日的水位下降")
    gear_thresholds: dict[str, float] = Field(
        default_factory=lambda: {"abundant": 0.80, "low": 0.55, "scarce": 0.30},
        description="水位比例 → 灌溉档下界（abundant/low/scarce 降序；低于 scarce 即 dry）",
    )
    moisture_by_gear: dict[str, float] = Field(
        default_factory=lambda: {"abundant": 1.0, "low": 0.85, "scarce": 0.7, "dry": 0.5},
        description="灌溉档 → 产量公式 moisture 系数",
    )

    @model_validator(mode="after")
    def _check_gear_tables(self) -> "HydrologyEvolutionParams":
        gears = {g.value for g in IrrigationGear}
        if set(self.gear_thresholds) != {"abundant", "low", "scarce"}:
            raise ValueError(
                "hydrology_evolution.gear_thresholds 必须恰好声明 abundant/low/scarce "
                "（dry 为兜底档，不设下界）"
            )
        a, lo, sc = (self.gear_thresholds[k] for k in ("abundant", "low", "scarce"))
        if not (1.0 >= a > lo > sc > 0.0):
            raise ValueError(
                "hydrology_evolution.gear_thresholds 必须满足 1 ≥ abundant > low > scarce > 0"
            )
        if set(self.moisture_by_gear) != gears:
            raise ValueError(
                "hydrology_evolution.moisture_by_gear 必须覆盖 abundant/low/scarce/dry 四档"
            )
        for gear, factor in self.moisture_by_gear.items():
            if not (0.0 < factor <= 1.0):
                raise ValueError(f"hydrology_evolution.moisture_by_gear[{gear}] 必须落在 (0, 1]")
        return self


class WaterSupplyParams(BaseModel):
    """单个水源（水井/河段）的库存与再生参数（P3a）。

    机制固定为：水库存量 0–capacity；每 tick 按 ``regeneration_per_tick × 水位比例``
    补水且不越容量；同一 tick 内所有取水合计不超过 ``extraction_limit_per_tick``。
    具体数值由地点配置提供（[调参]），缺省值保证旧世界能跑且两年基线不触顶。
    """

    capacity: float = Field(6000.0, gt=0, description="水源最大存量")
    initial_ratio: Optional[float] = Field(
        None, ge=0, le=1,
        description="开局存量占容量比例；None = 取开局 water_level_ratio",
    )
    regeneration_per_tick: float = Field(
        240.0, ge=0, description="水位比例 1.0 时每 tick 的补水量（实际按水位缩放）"
    )
    extraction_limit_per_tick: float = Field(
        2880.0, ge=0, description="同一 tick 内该水源允许被抽取的总量上限"
    )


# --------------------------------------------------------------------------
# E3 植被动态（02-ecology-profile-and-vegetation.md §7 白名单）
# --------------------------------------------------------------------------
class VegetationTypeParams(BaseModel):
    """单群落类型的数值参数（全量为白名单键，首轮值逐项拍板）。

    机制（02 文档 §3）：growth = base_growth_per_day × 各因子 × 承载余量；
    演替上迁需 biomass/capacity 连续 ``succession_up_sustained_ticks`` tick
    高于 ``succession_up_threshold_ratio``，下迁即时判定（恢复慢于退化）。
    litter/respiration 为按类型的日损耗率（kg/kg/日）——类型间周转率相差
    1–2 个数量级（草本年周转、森林百分年级），全局标量无法同时满足
    「森林稳定」与「草本演替」，故按类型表实现（键名沿用文档口径）。
    """

    base_growth_per_day: float = Field(..., gt=0, description="满因子日生长率（kg/m²/日）")
    max_biomass_per_m2: float = Field(..., gt=0, description="承载上限（kg/m²）")
    initial_biomass_per_m2: float = Field(
        ..., ge=0, description="初始生物量（kg/m²，数值白名单；禁用 Seed 推测值）"
    )
    succession_up_threshold_ratio: float = Field(..., gt=0, le=1, description="上迁阈值（占承载比）")
    succession_up_sustained_ticks: int = Field(..., ge=1, description="上迁需连续达标 tick 数")
    succession_down_threshold_ratio: float = Field(..., ge=0, le=1, description="下迁阈值（占承载比，即时判定）")
    maturity_ratio: float = Field(..., ge=0, le=1, description="繁殖成熟阈值（占承载比）")
    seed_output_coefficient: float = Field(..., ge=0, description="产种系数（kg 种子/kg 生物量/日）")

    @model_validator(mode="after")
    def _check_thresholds(self) -> "VegetationTypeParams":
        if self.initial_biomass_per_m2 > self.max_biomass_per_m2:
            raise ValueError("initial_biomass_per_m2 不得超过 max_biomass_per_m2")
        if self.succession_down_threshold_ratio >= self.succession_up_threshold_ratio:
            raise ValueError("succession_down_threshold_ratio 必须小于 succession_up_threshold_ratio（滞回）")
        return self


class VegetationTemperatureParams(BaseModel):
    """温度响应区间（分段线性：min 处 0，optimal 处 1，max 处 0）。"""

    min_c: float = Field(..., description="生长下限温度（°C）")
    optimal_c: float = Field(..., description="最适温度（°C）")
    max_c: float = Field(..., description="生长上限温度（°C）")

    @model_validator(mode="after")
    def _check_order(self) -> "VegetationTemperatureParams":
        if not (self.min_c < self.optimal_c < self.max_c):
            raise ValueError("temperature 必须满足 min_c < optimal_c < max_c")
        return self


class VegetationSoilParams(BaseModel):
    """土壤线性映射：soil_fertility(0–1) → 因子 [min_factor, max_factor]。"""

    min_factor: float = Field(..., gt=0, le=1)
    max_factor: float = Field(..., gt=0, le=1)

    @model_validator(mode="after")
    def _check_order(self) -> "VegetationSoilParams":
        if self.min_factor > self.max_factor:
            raise ValueError("soil.min_factor 不得大于 soil.max_factor")
        return self


class VegetationPressureParams(BaseModel):
    """环境胁迫压力累积与退化/恢复阈值（02 文档 §3.4）。

    压力驱动 = 气候因子（含季节）× 水位因子 × 旱情因子；低于 normal_threshold
    时按差额累积，否则按 decay_rate 衰减。mild/severe 即时迁移（退化可即时判定），
    恢复需连续 recovery_lag_ticks tick 处于正常带（恢复慢于退化）。
    """

    normal_threshold: float = Field(..., gt=0, le=1, description="正常带下界（低于即累积压力）")
    accumulation_rate: float = Field(..., gt=0, description="压力累积速率（单位差额/日）")
    decay_rate: float = Field(..., gt=0, description="压力衰减速率（/日）")
    mild_threshold: float = Field(..., gt=0, description="轻度退化压力阈值")
    severe_threshold: float = Field(..., gt=0, description="重度退化压力阈值")
    recovery_lag_ticks: int = Field(..., ge=1, description="恢复需连续缓解的 tick 数")

    @model_validator(mode="after")
    def _check_order(self) -> "VegetationPressureParams":
        if self.mild_threshold >= self.severe_threshold:
            raise ValueError("pressure.mild_threshold 必须小于 severe_threshold")
        return self


class VegetationAggregationParams(BaseModel):
    """Seed WorldCover → 斑块聚合参数（02 文档 §5.2，装配期一次性）。

    worldcover_map 为类别白名单（ESA WorldCover 码 → 群落类型）；
    ignored_classes 为显式排除类别（建成区/水体等非植被）；mask 内出现
    两表之外的类别即启动报错（失败关闭，不静默丢弃）。
    """

    worldcover_map: dict[int, str] = Field(..., min_length=1, description="类别 → 群落类型映射")
    ignored_classes: list[int] = Field(default_factory=list, description="显式排除的类别码")
    min_pixels: int = Field(..., ge=1, description="最小像元数过滤")
    max_patches: int = Field(..., ge=1, description="斑块数上限（超出保留最大者）")
    connectivity: int = Field(..., description="连通域邻接（4/8）")
    adjacency: int = Field(..., description="斑块间邻接定义（4/8）")

    @model_validator(mode="after")
    def _check_values(self) -> "VegetationAggregationParams":
        if self.connectivity not in (4, 8):
            raise ValueError("aggregation.connectivity 只支持 4 或 8")
        if self.adjacency not in (4, 8):
            raise ValueError("aggregation.adjacency 只支持 4 或 8")
        overlap = set(self.worldcover_map) & set(self.ignored_classes)
        if overlap:
            raise ValueError(f"aggregation.worldcover_map 与 ignored_classes 不得重叠：{sorted(overlap)}")
        return self


class VegetationParams(BaseModel):
    """植被动态参数根（02 文档 §7 五组键：类型表/因子曲线/演替/枯落/聚合）。

    litter_rate / respiration_rate 为按类型的日损耗率表（见 VegetationTypeParams
    说明）；演替链为 裸地→草本→灌木→森林（森林类型由斑块初始 WorldCover 类
    锚定，非森林出身经 forest_anchor_default 锚定，不随机切换）。
    """

    types: dict[str, VegetationTypeParams] = Field(..., min_length=1, description="群落类型表")
    temperature: VegetationTemperatureParams
    season_weight: dict[str, float] = Field(..., description="季节权重（四季）")
    water_factor_by_gear: dict[str, float] = Field(..., description="水位档 → 水分因子")
    stress_factor_by_drought: dict[str, float] = Field(..., description="旱情态 → 胁迫因子")
    soil: VegetationSoilParams
    litter_rate: dict[str, float] = Field(..., description="按类型枯落率（/日）")
    respiration_rate: dict[str, float] = Field(..., description="按类型呼吸损耗率（/日）")
    pressure: VegetationPressureParams
    forest_anchor_default: str = Field(..., description="非森林出身斑块的上迁森林类型")
    aggregation: VegetationAggregationParams

    @model_validator(mode="after")
    def _check_tables(self) -> "VegetationParams":
        seasons = {s.value for s in Season}
        if set(self.season_weight) != seasons:
            raise ValueError(f"vegetation.season_weight 必须恰好覆盖四季 {sorted(seasons)}")
        for season, weight in self.season_weight.items():
            if weight <= 0:
                raise ValueError(f"vegetation.season_weight[{season}] 必须为正")
        gears = {g.value for g in IrrigationGear}
        if set(self.water_factor_by_gear) != gears:
            raise ValueError(f"vegetation.water_factor_by_gear 必须恰好覆盖四档 {sorted(gears)}")
        for gear, factor in self.water_factor_by_gear.items():
            if not (0 < factor <= 1):
                raise ValueError(f"vegetation.water_factor_by_gear[{gear}] 必须落在 (0, 1]")
        droughts = {d.value for d in DroughtState}
        if set(self.stress_factor_by_drought) != droughts:
            raise ValueError(f"vegetation.stress_factor_by_drought 必须恰好覆盖四态 {sorted(droughts)}")
        for state, factor in self.stress_factor_by_drought.items():
            if not (0 < factor <= 1):
                raise ValueError(f"vegetation.stress_factor_by_drought[{state}] 必须落在 (0, 1]")
        if self.forest_anchor_default not in self.types:
            raise ValueError("vegetation.forest_anchor_default 必须出现在 types 表中")
        for field_name in ("litter_rate", "respiration_rate"):
            table = getattr(self, field_name)
            if set(table) != set(self.types):
                raise ValueError(f"vegetation.{field_name} 的键必须与 types 表完全一致")
            for community_type, rate in table.items():
                if rate < 0:
                    raise ValueError(f"vegetation.{field_name}[{community_type}] 不得为负")
        unmapped = set(self.aggregation.worldcover_map.values()) - set(self.types)
        if unmapped:
            raise ValueError(
                f"aggregation.worldcover_map 引用了 types 表外的群落类型：{sorted(unmapped)}"
            )
        return self


class NaturalConfig(BaseModel):
    climate_initial: ClimateInitialState
    hydrology_initial: HydrologyInitialState = Field(default_factory=HydrologyInitialState)
    hydrology_evolution: HydrologyEvolutionParams = Field(default_factory=HydrologyEvolutionParams)
    climate_evolution: ClimateEvolutionParams = Field(default_factory=ClimateEvolutionParams)
    # P3a 水源库存：key 为空间节点 id；未列出的节点不设库存（取水保持旧行为）。
    water_supply: dict[str, WaterSupplyParams] = Field(
        default_factory=lambda: {"well": WaterSupplyParams()}
    )
    # E3 植被动态：无该节 → 植被模块不注册（ecology profile 退化为
    # Climate+Ecology+Wildlife，缺省能跑）；坏值由上面的校验器启动即报错。
    vegetation: Optional[VegetationParams] = None
