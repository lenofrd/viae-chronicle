"""Simulation LOD 内核契约（ADR 010 §2.2；E2 最小实现）。

规范：``docs/design/systems/kernel/lod/00-overview.md``（§9 五项 2026-11-26 裁决）。

域中立（硬约束）：本模块不导入任何域、不解释主体语义、不定义「粗档怎么算」。
域在自身 ``advance`` 前注册主体，按 ``tier_of`` 选择**本域自己定义**的各档行为；
内核只负责策略求值、档位分发与档位变化事件。

确定性与时机：

- 每 tick 调度循环起点求值（``LodModule`` 声明 ``phase = PHASE_LOD``，先于
  ``PHASE_NATURAL``；见 ``core.world``）。
- 策略求值只吃 ``LodContext``（tick / 主体集合 / BudgetHint / seed）；本版策略
  无随机需求，``seed`` 仅透传，未来随机策略只允许走 seeded ``random.Random``。
- 首次求值只建立基线档位，不发事件；此后只有档位实际变化才发一次
  ``lod_tier_changed``（同 tick 幂等，无变化不发）。

粗档不是冻结：内核不下发任何「停摆」语义，粗档主体仍由域按自己的粗档规则演化。
档位转换守恒（种群/生物量/库存/能量/年龄/空间状态不凭空增减）是域职责；
本模块提供 ``LodTransition`` 供域在转换钩子中自行对账。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Mapping, Protocol, runtime_checkable

from .replay import ProjectionBase
from .world import PHASE_LOD

LOD_TIER_CHANGED_EVENT = "lod_tier_changed"


class DetailTier(str, Enum):
    """三档细节（§9-1 裁决）：字符串落配置与事件载荷。"""

    FINE = "fine"
    NORMAL = "normal"
    COARSE = "coarse"


def _require_non_empty(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} 必须是非空字符串，实际为 {value!r}")
    return value


@dataclass(frozen=True, order=True)
class SubjectRef:
    """需要档位决策的主体 ``(domain, subject_id)``；内核不解释其语义。

    主体身份按 ``(domain, subject_id)`` 全序，便于事件与快照的确定性排序。
    """

    domain: str
    subject_id: str

    def __post_init__(self) -> None:
        _require_non_empty(self.domain, "SubjectRef.domain")
        _require_non_empty(self.subject_id, "SubjectRef.subject_id")

    @property
    def key(self) -> str:
        """稳定字符串键 ``domain:subject_id``（事件 / 快照 / 配置共用）。"""
        return f"{self.domain}:{self.subject_id}"

    @classmethod
    def parse(cls, spec: str) -> "SubjectRef":
        """解析 ``domain:subject_id``；缺冒号或空段显式报错（不猜测）。"""
        if not isinstance(spec, str) or ":" not in spec:
            raise ValueError(
                f"主体标识必须是 'domain:subject_id'，实际为 {spec!r}"
            )
        domain, subject_id = spec.split(":", 1)
        return cls(domain=domain.strip(), subject_id=subject_id.strip())


@dataclass(frozen=True)
class LodContext:
    """每 tick 供给策略的只读输入（§3）。"""

    tick: int
    subjects: tuple[SubjectRef, ...] = ()
    budget: Mapping[str, int] = field(default_factory=dict)
    seed: int = 0


@dataclass(frozen=True)
class LodTransition:
    """一次档位变化（域可在自身转换钩子中据此做守恒对账）。"""

    subject: SubjectRef
    old_tier: DetailTier
    new_tier: DetailTier

    def payload(self) -> dict[str, object]:
        return {
            "subject": self.subject.key,
            "domain": self.subject.domain,
            "subject_id": self.subject.subject_id,
            "old_tier": self.old_tier.value,
            "new_tier": self.new_tier.value,
            "cause": "policy",
        }


@runtime_checkable
class LodPolicy(Protocol):
    """策略协议：纯函数式，把上下文映射为主体 → 档位。"""

    name: str

    def evaluate(self, ctx: LodContext) -> Mapping[SubjectRef, DetailTier]: ...


@dataclass(frozen=True)
class UniformPolicy:
    """全体同档（缺省 policy；§9-2 裁决缺省 uniform + normal）。"""

    default_tier: DetailTier = DetailTier.NORMAL
    name: str = "uniform"

    def evaluate(self, ctx: LodContext) -> Mapping[SubjectRef, DetailTier]:
        return {subject: self.default_tier for subject in ctx.subjects}


@dataclass(frozen=True)
class ManualPolicy:
    """显式指派 + 默认档（未指派主体取 ``default_tier``）。"""

    assignments: Mapping[SubjectRef, DetailTier] = field(default_factory=dict)
    default_tier: DetailTier = DetailTier.NORMAL
    name: str = "manual"

    def evaluate(self, ctx: LodContext) -> Mapping[SubjectRef, DetailTier]:
        return {
            subject: self.assignments.get(subject, self.default_tier)
            for subject in ctx.subjects
        }


class LodManager:
    """内核侧档位管理器（World 持有；域经 ``world.lod`` 访问）。

    不写域状态、不读域状态，只维护主体登记与档位表。
    """

    def __init__(
        self,
        policy: LodPolicy,
        *,
        seed: int = 0,
        budget: Mapping[str, int] | None = None,
    ) -> None:
        if not isinstance(policy, LodPolicy):
            raise ValueError(
                f"policy 必须实现 LodPolicy（name + evaluate），实际为 {type(policy).__name__}"
            )
        self._policy = policy
        self._seed = int(seed)
        checked_budget = dict(budget or {})
        for domain, value in checked_budget.items():
            if not isinstance(domain, str) or not domain.strip():
                raise ValueError(f"budget 的 domain 必须是非空字符串，实际为 {domain!r}")
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"budget[{domain!r}] 必须是非负整数，实际为 {value!r}")
        self._budget = checked_budget
        self._subjects: list[SubjectRef] = []
        self._tiers: dict[SubjectRef, DetailTier] = {}
        self._evaluated = False

    @property
    def policy_name(self) -> str:
        return self._policy.name

    @property
    def subjects(self) -> tuple[SubjectRef, ...]:
        return tuple(self._subjects)

    @property
    def budget(self) -> Mapping[str, int]:
        return dict(self._budget)

    def register(self, domain: str, subject_id: str) -> SubjectRef:
        """登记主体（幂等）；返回稳定引用。域在自身 advance 前调用。"""
        subject = SubjectRef(domain=domain, subject_id=subject_id)
        if subject not in self._subjects:
            self._subjects.append(subject)
        return subject

    def _resolve(self, subject: SubjectRef | str) -> SubjectRef:
        if isinstance(subject, str):
            subject = SubjectRef.parse(subject)
        if not isinstance(subject, SubjectRef):
            raise ValueError(
                f"主体必须是 SubjectRef 或 'domain:subject_id'，实际为 {subject!r}"
            )
        return subject

    def evaluate(self, tick: int) -> list[LodTransition]:
        """每 tick 起点求值；返回本轮档位变化（按主体全序，确定性）。"""
        if isinstance(tick, bool) or not isinstance(tick, int):
            raise ValueError(f"tick 必须是整数，实际为 {tick!r}")
        ctx = LodContext(
            tick=tick,
            subjects=tuple(self._subjects),
            budget=dict(self._budget),
            seed=self._seed,
        )
        result = self._policy.evaluate(ctx)
        if not isinstance(result, Mapping):
            raise ValueError(
                f"策略 {self._policy.name!r} 的 evaluate 必须返回 Mapping，"
                f"实际为 {type(result).__name__}"
            )
        missing = [subject.key for subject in self._subjects if subject not in result]
        unknown = sorted(subject.key for subject in result if subject not in self._subjects)
        if missing or unknown:
            raise ValueError(
                f"策略 {self._policy.name!r} 返回的档位表与登记主体不一致："
                f"缺 {missing}，多 {unknown}"
            )
        tiers: dict[SubjectRef, DetailTier] = {}
        for subject in self._subjects:
            tier = result[subject]
            if not isinstance(tier, DetailTier):
                raise ValueError(
                    f"策略返回的档位必须是 DetailTier，主体 {subject.key} 实际为 {tier!r}"
                )
            tiers[subject] = tier

        transitions: list[LodTransition] = []
        if self._evaluated:
            for subject in sorted(self._subjects):
                old = self._tiers.get(subject)
                new = tiers[subject]
                if old is not None and old is not new:
                    transitions.append(LodTransition(subject, old, new))
        self._tiers = tiers
        self._evaluated = True
        return transitions

    def tier_of(self, subject: SubjectRef | str) -> DetailTier:
        """查询当前档位；未登记 / 尚未求值即 KeyError（不猜测默认档）。"""
        resolved = self._resolve(subject)
        if resolved not in self._tiers:
            raise KeyError(
                f"主体 {resolved.key} 没有可用档位（未登记或尚未求值）"
            )
        return self._tiers[resolved]

    def snapshot(self) -> dict[str, object]:
        """当轮档位表（供快照投影；键按主体全序，确定性）。"""
        return {
            "policy": self._policy.name,
            "tiers": {
                subject.key: self._tiers[subject].value
                for subject in sorted(self._tiers)
            },
        }


class LodModule:
    """调度模块：每 tick 起点求值并写 ``lod_tier_changed`` 事件（§9-3/§9-4）。

    仅在世界配置含 ``lod`` 节时由 ``world.assembly.build_world`` 注册；
    缺省不注册，既有 profile 行为与事件流零变化。
    """

    name = "lod"
    phase = PHASE_LOD
    depends_on: list[str] = []

    def __init__(self, manager: LodManager) -> None:
        self.manager = manager

    def step(self, world) -> None:
        world.lod = self.manager
        for transition in self.manager.evaluate(world.current_tick):
            world.event_log.append(
                tick=world.current_tick,
                event_type=LOD_TIER_CHANGED_EVENT,
                payload=transition.payload(),
            )


class LodProjection(ProjectionBase):
    """回放投影：从 ``lod_tier_changed`` 重建当轮档位表。

    档位表不属于三个领域状态容器（``WorldState`` 只允许 environment /
    human / wildlife），故写入 ``ReplayResult.lod_tiers``，由组装层消费。
    """

    def _on_lod_tier_changed(self, payload: dict, tick: int) -> bool:
        subject = payload.get("subject")
        new_tier = payload.get("new_tier")
        if not isinstance(subject, str) or not isinstance(new_tier, str):
            return False
        try:
            tier = DetailTier(new_tier)
        except ValueError:
            return False
        self._engine.lod_tiers[subject] = tier.value
        return True


def subjects_of(manager: LodManager) -> Iterable[SubjectRef]:
    """便捷只读迭代（保持登记顺序）；供域侧列举自身主体。"""
    return manager.subjects
