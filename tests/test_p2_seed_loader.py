"""P2 Environment Seed Loader 验收（ADR 011 §2 P2）。

fixture 驱动：临时目录内生成小型 GeoTIFF / GeoPackage 与 manifest，
覆盖「可重复加载、失败关闭、NoData 不当零、mask 决定范围、未接入资产显式报告」。
真实数据包验收见 ``.check/`` 脚本（不入库）。
"""
from __future__ import annotations

from dataclasses import FrozenInstanceError

import hashlib
import json
import struct
from pathlib import Path

import numpy as np
import pyogrio
import pytest
import rasterio
from pyogrio.raw import write as write_vectors
from rasterio.crs import CRS

from vale.config.schema.environment_seed import (
    EnvironmentSeedConfig,
    SeedAnchor,
    SeedAsset,
    SeedGrid,
    SeedLocation,
    SeedScope,
    SeedSource,
    SeedWatershed,
)
from vale.core.grid_space import CellValidity
from vale.world.seed_loader import UNSUPPORTED_MESSAGE, SeedLoadError, load_environment_seed

WORLD_ID = "brookvale-town-001"
PROJ = (
    "+proj=aea +lat_1=30 +lat_2=36 +lat_0=33 +lon_0=108.5 +datum=WGS84 "
    "+units=m +no_defs +type=crs"
)
FRAGMENTS = [
    'PROJECTION["Albers_Conic_Equal_Area"]',
    'PARAMETER["standard_parallel_1",30]',
    'UNIT["metre",1',
]
WIDTH, HEIGHT = 8, 6
TRANSFORM = [30.0, 0.0, 1000.0, 0.0, -30.0, 2000.0]
PACKAGE = "env_seed_fixture"
MANIFEST_DIR = f"processed/{PACKAGE}/"
MANIFEST = "seed_manifest.json"

MASK_CELLS = [(1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (1, 6), (1, 7), (2, 1), (2, 2), (2, 3)]
WATERSHED_CELLS = [(1, 1), (1, 2), (2, 1)]
DEM_NODATA_CELL = (0, 1)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_raster(path: Path, values: np.ndarray, dtype: str, nodata: float | None) -> None:
    with rasterio.open(
        path, "w", driver="GTiff", width=values.shape[1], height=values.shape[0],
        count=1, dtype=dtype, crs=PROJ, transform=rasterio.Affine(*TRANSFORM), nodata=nodata,
    ) as dataset:
        dataset.write(values.astype(dtype), 1)


def _wkb_line(points: list[tuple[float, float]]) -> bytes:
    body = b"".join(struct.pack("<dd", x, y) for x, y in points)
    return struct.pack("<BII", 1, 2, len(points)) + body


def _asset(asset_id: str, file: str, **kwargs) -> dict:
    return {"asset_id": asset_id, "file": MANIFEST_DIR + file, "status": "active",
            "lineage": "fixture", **kwargs}


def _build_package(
    tmp_path: Path,
    *,
    scope_pixel_count: int = len(MASK_CELLS),
    dem_contract_nodata: float | None = -9999,
    feature_count: int = 1,
    grid_crs: str = PROJ,
) -> tuple[EnvironmentSeedConfig, Path]:
    cache_root = tmp_path / "cache"
    package_dir = cache_root / PACKAGE
    package_dir.mkdir(parents=True)

    dem = np.zeros((HEIGHT, WIDTH), dtype="float32")
    dem[DEM_NODATA_CELL] = -9999.0
    dem[1, 1] = -9999.0  # mask 内的 NoData：查询必须返回 None，不当 0
    dem[2, 3] = 12.5
    dem[2, 2] = 0.0  # Mask 内的真实零值：查询应返回 0.0 而非 None
    mask = np.zeros((HEIGHT, WIDTH), dtype="uint8")
    for row, col in MASK_CELLS:
        mask[row, col] = 1
    watershed = np.zeros((HEIGHT, WIDTH), dtype="uint8")
    for row, col in WATERSHED_CELLS:
        watershed[row, col] = 1
    tpi = np.zeros((HEIGHT, WIDTH), dtype="float32")
    tpi[1, 2] = 5.0
    cover = np.zeros((HEIGHT, WIDTH), dtype="uint8")
    cover[1, 2] = 10  # ESA WorldCover 林地类码

    _write_raster(package_dir / "dem.tif", dem, "float32", -9999)
    _write_raster(package_dir / "mask.tif", mask, "uint8", None)
    _write_raster(package_dir / "watershed.tif", watershed, "uint8", 0)
    _write_raster(package_dir / "tpi_300m.tif", tpi, "float32", -9999)
    _write_raster(package_dir / "worldcover.tif", cover, "uint8", 0)
    write_vectors(
        package_dir / "rivers.gpkg",
        np.array([_wkb_line([(1000.0, 1980.0), (1030.0, 1950.0), (1040.0, 1940.0)])], dtype=object),
        [np.array([7], dtype="int32")],
        np.array(["id"], dtype=object),
        geometry_type="LineString", layer="rivers", driver="GPKG", crs=PROJ,
    )

    wkt = CRS.from_user_input(PROJ).to_wkt()
    raster_entry = dict(width=WIDTH, height=HEIGHT, transform=TRANSFORM, crs=wkt)
    manifest = {
        "seed": "env-seed-fixture-v1",
        "data_root": "FixtureData",
        "published": {"package_dir": MANIFEST_DIR},
        "anchor": {"lon": 104.0, "lat": 35.0, "albers_xy": [1000.0, 2000.0]},
        "grid": {"crs": grid_crs, "resolution_m": 30.0, "nodata": -9999,
                 "width": WIDTH, "height": HEIGHT, "transform": TRANSFORM},
        "scope": {"shape": "circle", "radius_m": 100.0, "area_km2": 0.009,
                  "pixel_count": scope_pixel_count, "mask_asset": "sim_extent_mask"},
        "core_watershed": {"asset": "watershed", "area_km2": 0.0027,
                           "share_of_scope_pct": 30.0},
        "assets": [
            _asset("dem", "dem.tif", format="GeoTIFF", dtype="float32",
                   nodata=dem_contract_nodata, size_bytes=(package_dir / "dem.tif").stat().st_size,
                   sha256=_sha256(package_dir / "dem.tif"), **raster_entry),
            _asset("sim_extent_mask", "mask.tif", format="GeoTIFF", dtype="uint8",
                   nodata=None, size_bytes=(package_dir / "mask.tif").stat().st_size,
                   sha256=_sha256(package_dir / "mask.tif"), **raster_entry),
            _asset("watershed", "watershed.tif", format="GeoTIFF", dtype="uint8",
                   nodata=0, size_bytes=(package_dir / "watershed.tif").stat().st_size,
                   sha256=_sha256(package_dir / "watershed.tif"), **raster_entry),
            _asset("tpi_300m", "tpi_300m.tif", format="GeoTIFF", dtype="float32",
                   nodata=-9999, size_bytes=(package_dir / "tpi_300m.tif").stat().st_size,
                   sha256=_sha256(package_dir / "tpi_300m.tif"), **raster_entry),
            _asset("worldcover", "worldcover.tif", format="GeoTIFF", dtype="uint8",
                   nodata=0, size_bytes=(package_dir / "worldcover.tif").stat().st_size,
                   sha256=_sha256(package_dir / "worldcover.tif"), **raster_entry),
            _asset("rivers", "rivers.gpkg", format="GeoPackage", layer="rivers",
                   geometry_types=["LineString"], feature_count=feature_count,
                   bounds_albers_m=[1000.0, 1940.0, 1040.0, 1980.0],
                   size_bytes=(package_dir / "rivers.gpkg").stat().st_size,
                   sha256=_sha256(package_dir / "rivers.gpkg")),
        ],
    }
    manifest_path = package_dir / MANIFEST
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    assets = []
    for entry in manifest["assets"]:
        data = {
            key: value for key, value in entry.items()
            if key in SeedAsset.model_fields and value is not None
        }
        assets.append(SeedAsset(**data))

    seed = EnvironmentSeedConfig(
        seed_id="env-seed-fixture-v1",
        manifest_file=MANIFEST,
        manifest_package_dir=MANIFEST_DIR,
        data_root_name="FixtureData",
        anchor=SeedAnchor(world_ref=WORLD_ID, lon=104.0, lat=35.0, albers_xy=[1000.0, 2000.0]),
        grid=SeedGrid(crs=grid_crs, wkt_fragments=FRAGMENTS, resolution_m=30.0,
                      nodata=-9999, width=WIDTH, height=HEIGHT, transform=TRANSFORM),
        scope=SeedScope(shape="circle", radius_m=100.0, area_km2=0.009,
                        pixel_count=scope_pixel_count, mask_asset="sim_extent_mask"),
        core_watershed=SeedWatershed(asset="watershed", area_km2=0.0027,
                                     share_of_scope_pct=30.0),
        source=SeedSource(repository="fixture", revision="deadbeef", channel="test",
                          license="fixture", release=None),
        location=SeedLocation(package_dir=PACKAGE),
        required_assets=assets,
    )
    return seed, cache_root


def _load(tmp_path: Path, **kwargs):
    seed, cache_root = _build_package(tmp_path, **kwargs)
    return load_environment_seed(WORLD_ID, seed, cache_root)


# ---------------------------------------------------------------------------
# 一、可重复加载 + 只读视图
# ---------------------------------------------------------------------------


def test_loads_frozen_assets_into_readonly_views(tmp_path: Path) -> None:
    view = _load(tmp_path)
    assert view.asset_ids == (
        "dem", "sim_extent_mask", "tpi_300m", "watershed", "worldcover", "rivers",
    )
    assert view.mask_cell_count == len(MASK_CELLS)
    assert view.watershed_cell_count == len(WATERSHED_CELLS)
    assert view.watershed_area_km2 == pytest.approx(0.0027, abs=1e-9)
    assert view.grid.mask_defined is True
    assert view.grid.validity(1, 1) is CellValidity.VALID
    assert view.grid.validity(0, 0) is CellValidity.MASKED
    assert view.grid.validity(HEIGHT, 0) is CellValidity.OUT_OF_BOUNDS
    for layer in view.rasters.values():
        assert layer.values.flags.writeable is False
    assert view.vectors["rivers"].feature_count == 1
    assert view.vectors["rivers"].bounds == (1000.0, 1940.0, 1040.0, 1980.0)


def test_readonly_view_is_deeply_immutable(tmp_path: Path) -> None:
    """2026-11-30 修复：字段不可替换、容器不可增删、数组只读且返回副本。"""
    view = _load(tmp_path)
    dem = view.rasters["dem"]

    with pytest.raises(FrozenInstanceError):
        dem.nodata = 0.0  # type: ignore[misc]

    snapshot = dem.values
    with pytest.raises(ValueError):
        snapshot[0, 0] = 1.0
    with pytest.raises(ValueError):
        view.rasters["worldcover"].values[0, 0] = 0

    with pytest.raises(TypeError):
        view.rasters["evil"] = dem  # type: ignore[index]
    with pytest.raises(AttributeError):
        view.rasters.clear()  # type: ignore[attr-defined]
    with pytest.raises(TypeError):
        view.vectors["rivers"].attributes["name"] = ("x",)  # type: ignore[index]


def test_nodata_is_preserved_and_never_treated_as_zero(tmp_path: Path) -> None:
    view = _load(tmp_path)
    dem = view.rasters["dem"]
    row, col = DEM_NODATA_CELL
    assert dem.value(row, col) == -9999.0
    assert dem.is_nodata(row, col) is True
    assert dem.nodata_count == 2
    # 真实零值保持 0，不被 NoData 口径污染。
    assert dem.value(3, 3) == 0.0
    assert dem.is_nodata(3, 3) is False
    # 掩膜资产无 NoData 声明：0 是有效类值，不是缺失。
    mask = view.rasters["sim_extent_mask"]
    assert mask.nodata is None and mask.is_nodata(0, 0) is False
    with pytest.raises(ValueError, match="越界"):
        dem.value(HEIGHT, 0)


def test_same_seed_same_config_loads_identically(tmp_path: Path) -> None:
    seed, cache_root = _build_package(tmp_path)
    first = load_environment_seed(WORLD_ID, seed, cache_root)
    second = load_environment_seed(WORLD_ID, seed, cache_root)
    assert first.asset_ids == second.asset_ids
    assert first.mask_cell_count == second.mask_cell_count
    assert first.grid_spec == second.grid_spec
    for asset_id in first.rasters:
        assert np.array_equal(first.rasters[asset_id].values, second.rasters[asset_id].values)
    assert first.vectors["rivers"].geometries == second.vectors["rivers"].geometries


def test_mask_uses_compact_bitmap_not_tuple_set(tmp_path: Path) -> None:
    """349,046 有效像元需紧凑表示（老板 2026-11-26 裁决）：位图而非 tuple 集合。"""
    view = _load(tmp_path)
    assert isinstance(view.grid._mask, bytearray)
    assert len(view.grid._mask) == (HEIGHT * WIDTH + 7) // 8


def test_unsupported_assets_are_reported_explicitly(tmp_path: Path) -> None:
    view = _load(tmp_path)
    assert view.unsupported_assets == ("soil", "climate")
    assert UNSUPPORTED_MESSAGE in view.notes


# ---------------------------------------------------------------------------
# 二、失败关闭
# ---------------------------------------------------------------------------


def test_hash_mismatch_fails_closed(tmp_path: Path) -> None:
    seed, cache_root = _build_package(tmp_path)
    dem_path = cache_root / PACKAGE / "dem.tif"
    dem_path.write_bytes(dem_path.read_bytes() + b"\x00")
    with pytest.raises(SeedLoadError) as excinfo:
        load_environment_seed(WORLD_ID, seed, cache_root)
    assert excinfo.value.code == "seed_contract"
    assert "file_hash" in (excinfo.value.report.issue_codes() if excinfo.value.report else [])


def test_missing_file_fails_closed(tmp_path: Path) -> None:
    seed, cache_root = _build_package(tmp_path)
    (cache_root / PACKAGE / "mask.tif").unlink()
    with pytest.raises(SeedLoadError) as excinfo:
        load_environment_seed(WORLD_ID, seed, cache_root)
    assert excinfo.value.code == "seed_contract"


def test_mask_must_define_simulation_extent(tmp_path: Path) -> None:
    with pytest.raises(SeedLoadError) as excinfo:
        _load(tmp_path, scope_pixel_count=len(MASK_CELLS) + 1)
    assert excinfo.value.code == "mask_pixel_count"


def test_crs_mismatch_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(SeedLoadError) as excinfo:
        _load(tmp_path, grid_crs="+proj=utm +zone=49 +datum=WGS84 +units=m +no_defs +type=crs")
    assert excinfo.value.code == "raster_crs"


def test_asset_nodata_must_match_frozen_contract(tmp_path: Path) -> None:
    with pytest.raises(SeedLoadError) as excinfo:
        _load(tmp_path, dem_contract_nodata=-1)
    assert excinfo.value.code == "raster_nodata"


def test_vector_feature_count_must_match_frozen_contract(tmp_path: Path) -> None:
    with pytest.raises(SeedLoadError) as excinfo:
        _load(tmp_path, feature_count=2)
    assert excinfo.value.code == "vector_feature_count"


def test_world_identity_binding_is_enforced(tmp_path: Path) -> None:
    seed, cache_root = _build_package(tmp_path)
    with pytest.raises(SeedLoadError) as excinfo:
        load_environment_seed("other-world", seed, cache_root)
    assert excinfo.value.code == "world_binding"


def test_vector_reader_returns_geometry_for_sorting(tmp_path: Path) -> None:
    """pyogrio 0.13 的 raw.read 为 (meta, fids, geometry, field_data)；几何必须可读。"""
    seed, cache_root = _build_package(tmp_path)
    view = load_environment_seed(WORLD_ID, seed, cache_root)
    layer = view.vectors["rivers"]
    assert len(layer.geometries) == 1 and layer.geometries[0][:5] == b"\x01\x02\x00\x00\x00"
    assert isinstance(pyogrio.__version__, str)
