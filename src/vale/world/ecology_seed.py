"""E4 数据集成边界：Ecology Seed → 鸟类物种目录（02 文档 §5）。

装配期一次性转换：读 ``ecology_seed`` 包的 ``taxa``（5 鸟）与 ``traits.diet``，
产出只读 ``WildlifeSpeciesCatalog``（species_id / 学名 / 中文名 / 食性 / 角色）。
此后运行时不再读 Seed；数值由 ``wildlife_params`` 提供。

复用 EX-0 的 ``validate_ecology_seed_package`` 冻结契约校验（启动即报错），
并核对配置 ``wildlife_params.species`` 键与 Seed 鸟类 **一一对应**（缺失/多余
启动即报错）。本文件只在 ``world/assembly.build_world`` 调用，Environment 与
Wildlife 模块均不导入。
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from vale.config.schema.ecology_seed import EcologySeedConfig
from vale.config.schema.wildlife_params import WildlifeParams
from vale.world.seed_contract import resolve_cache_root, validate_ecology_seed_package

# Seed taxa.notes 中 role= 标记的鸟角色；E4 只建模鸟（predator/herbivore），
# 植物 producer 不进种群目录。
_BIRD_ROLES = {"predator", "herbivore"}
_ROLE_RE = re.compile(r"role=(\w+)")


@dataclass(frozen=True)
class SpeciesProfile:
    """单物种静态画像（来自 Seed，运行时只读）。"""

    species_id: str
    scientific_name: str
    common_name: str
    diet: str  # traits.diet：carnivore / omnivore / granivore ...
    role: str  # taxa.notes role：predator / herbivore


@dataclass(frozen=True)
class WildlifeSpeciesCatalog:
    """鸟类物种目录（仅 Seed 5 鸟），运行时只读。"""

    seed_id: str
    species: dict[str, SpeciesProfile] = field(default_factory=dict)

    def __contains__(self, species_id: str) -> bool:
        return species_id in self.species

    def get(self, species_id: str) -> SpeciesProfile | None:
        return self.species.get(species_id)


def _read_csv(path: Path) -> list[dict[str, str]]:
    # utf-8-sig：Seed CSV 带 BOM，默认 utf-8 会让首列键带 \ufeff。
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _role_from_notes(notes: str) -> str | None:
    m = _ROLE_RE.search(notes or "")
    return m.group(1) if m else None


def build_wildlife_species_catalog(
    world_id: str,
    ecology_seed_cfg: EcologySeedConfig,
    wildlife_params: WildlifeParams,
    cache_root: Path | None = None,
) -> WildlifeSpeciesCatalog:
    """从 Ecology Seed 构建鸟类物种目录，并与配置 species 表核对。

    任一不符（world 绑定、契约校验、配置键不一致）均在此失败关闭（启动即报错）。
    """
    # 世界身份绑定
    if ecology_seed_cfg.world_ref != world_id:
        raise ValueError(
            f"ecology_seed.world_ref={ecology_seed_cfg.world_ref!r} 与 world_id="
            f"{world_id!r} 不一致：世界身份绑定失败"
        )

    root = Path(cache_root) if cache_root is not None else resolve_cache_root()
    report = validate_ecology_seed_package(ecology_seed_cfg, root)
    if not report.ok:
        raise ValueError(
            "Ecology Seed 静态契约校验失败："
            + "；".join(f"[{i.code}] {i.message}" for i in report.issues)
        )

    package_dir = root / ecology_seed_cfg.location.package_dir
    taxa_rows = _read_csv(package_dir / "taxa.csv")
    traits_rows = _read_csv(package_dir / "traits.csv")

    diets: dict[str, str] = {}
    for row in traits_rows:
        if row.get("trait_name") == "diet":
            diets[row["taxon_id"]] = row.get("trait_value", "")

    species: dict[str, SpeciesProfile] = {}
    for row in taxa_rows:
        if row.get("rank") != "species":
            continue
        role = _role_from_notes(row.get("notes", ""))
        if role not in _BIRD_ROLES:
            continue
        sid = row["taxon_id"]
        species[sid] = SpeciesProfile(
            species_id=sid,
            scientific_name=row.get("scientific_name", ""),
            common_name=row.get("common_name_zh", ""),
            diet=diets.get(sid, ""),
            role=role,
        )

    # 配置 species 键与 Seed 鸟类一一对应（02 文档 §7：缺失/多余启动即报错）
    seed_ids = set(species)
    cfg_ids = set(wildlife_params.species)
    if seed_ids != cfg_ids:
        missing = sorted(seed_ids - cfg_ids)
        extra = sorted(cfg_ids - seed_ids)
        raise ValueError(
            "wildlife 配置 species 与 Seed 鸟类不一致："
            f"Seed 有但配置缺={missing} 配置有但 Seed 无={extra}"
        )

    return WildlifeSpeciesCatalog(seed_id=ecology_seed_cfg.seed_id, species=species)
