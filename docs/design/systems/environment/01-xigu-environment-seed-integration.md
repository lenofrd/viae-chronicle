# Xigu Environment Seed 接入计划

> [单镇首版](../../00-overview.md) · 环境数据已接入。正式世界还依赖独立生态包。缓存根由 `VALE_SEED_CACHE` 指定，用 `python -m scripts.check_seed --seed all` 同时核对两个包。下文的 P0–P2 是当时的实施计划。

---

> **状态：规划；当前建议只推进 P0–P2。** 本文是 ADR 011 的实施分解，不代表相关代码或导入验收已完成。

## 1. 数据源基线

- 仓库：`lenofrd/Xigu-Ecology-Data`
- 基线分支/提交：`main` / `52e0d5517ea7d3d83c5641b9cf714d26fefe2944`
- Seed：Environment Seed v2，发布清单 `processed/environment_seed_v2/seed_manifest_v3.json`
- 数据契约文档：`Documentation/Environment_Seed_v1_数据契约.md`（文档版本 v3，2026-11-25）
- Viae 基线：`ecology-foundation` / `db6bf72be9c4936777b6a03a25645eb1c151e29f`

该基线包含 30 m 地形/地形衍生/WorldCover/范围掩膜/流域掩膜及河段矢量；土壤与气候作为独立数据集分别以 250 m、900 m 发布。数据资产、manifest 和 SQLite 登记属于 Xigu 仓库；本计划不要求将数据二进制提交到 Viae。

## 2. 阶段计划

### P0 — 数据契约与世界身份冻结

**任务**
- 核对 Viae 既有 Brookvale Location/World 生成身份与 Xigu `brookvale-town-001` 的映射，确认唯一 world/location identity。
- 固定 Seed manifest 版本、数据包获取方式、许可与来源、资产清单、SHA-256。
- 明确 CRS 完整定义、Transform、尺寸、分辨率、单位、NoData、模拟范围 Mask、河段几何裁剪口径。
- 明确外部数据包在运行环境中的定位方式；不把本地绝对路径写入世界配置或事件。
- 明确 Seed 升级策略：版本显式切换，旧版本可追溯，不原地覆盖。

**验收**
- 有一份被 Viae 识别的 Seed 描述及校验规则。
- 合法 Seed 可通过静态契约验证；错误版本、哈希、CRS、Transform、Mask 或必需资产缺失时明确拒绝。
- 不需要启动生态模拟，也不修改 Xigu 原始/处理数据。

### P1 — Kernel GridSpace 最小能力

**任务**
- 定义 GridSpec、CellRef、稳定网格身份、坐标/像元互转。
- 定义边界、NoData/无效 Cell、轴序、像元中心/边界约定。
- 实现最小点定位、四/八邻域与窗口查询。
- 定义现有 Spatial Unit/SpatialNode 与 Cell/Cell 集合的显式映射。
- 保持 SpatialIndex、DistanceEdge、Dijkstra/可达性与移动时间语义不变。

**验收**
- 同一坐标与同一 GridSpec 稳定映射到同一 Cell；越界与 Mask 外位置可明确识别。
- 多分辨率 GridSpec 不会因相同 row/col 被误认为同一 Cell。
- 河段/田块/聚落节点可以引用栅格位置或覆盖范围。
- 现有移动路径和成本基线不受影响。
- 不创建每像元一个 SpatialNode。

### P2 — Environment Seed Loader

**任务**
- Loader 放在 World Assembly / 数据集成边界，不放进 Environment 领域内部。
- 读取权威 manifest，校验版本、资产路径、SHA-256、CRS、Transform、尺寸、单位、NoData、Mask 和数据来源。
- 首批接入 DEM、slope、aspect、TPI、WorldCover、sim_extent_mask、watershed 与 rivers。
- SoilGrids 250 m、CHELSA 900 m 以独立 GridSpec 加载；按目标数据网格显式处理 Mask，不伪装为 30 m。
- Loader 输出与领域 IO 解耦的只读数据视图/初始输入；Environment 将其解释为自身状态。

**验收**
- 同一 Seed、同一配置可重复加载，网格身份、索引和摘要一致。
- 哈希或空间契约不符时失败关闭；NoData 不被当作零。
- 圆形模拟范围由 `sim_extent_mask` 决定；watershed 不被误用为全域 Mask。
- 加载过程只读 Xigu 数据，不复制 GIS 分析管线，不修改源资产。
- 能报告未支持的资产或变量，不静默丢弃。

### P3 — Environment 动态状态（后续阶段）

- 将静态输入转换为 Environment 拥有的地形、土壤、水文、气候、植被初始状态。
- 明确每个变量采用栅格、斑块、河段、田块或混合表达的依据。
- 建立 Environment 独立于 Human Society 的初始化、推进、观察、回放闭环。
- 不把 WorldCover 类别直接当作森林生物量/年龄结构；不把 CHELSA 气候态当作逐日天气；不把 SOC 静态值当作动态碳循环。

### P4 — Wildlife 与跨域生态循环（后续阶段）

- Wildlife 使用环境查询获取栖息地/食物/水条件；动物个体或种群不强制一像元一实体。
- 明确种群空间分布、觅食、饮水、迁移和死亡表达。
- 通过跨域影响契约处理植被消耗、排泄、尸体、分解与养分回归。
- 以守恒、确定性、回放和多物种生态闭环验收。

## 3. 当前优先级裁决

| 阶段 | 当前决定 | 原因 |
|---|---|---|
| P0 | **立即推进** | 不冻结数据/身份契约，后续导入会产生不可追溯耦合 |
| P1 | **在 P0 契约明确后推进** | 先补通用空间能力，避免将栅格误塞进现有移动拓扑 |
| P2 | **P1 最小能力通过后推进** | 证明真实 Seed 可验证、可重复加载 |
| P3 | 暂缓 | 先验证真实数据与状态模型边界，不提前扩张生态复杂度 |
| P4 | 暂缓 | 依赖 Environment 状态模型和 Ecology Seed，不能由静态地理 Seed 直接推出 |

## 4. 明确不做

- 不把 Xigu 仓库整体并入 Viae，也不把原始/处理栅格、矢量或 SQLite 复制进 Viae Git。
- 不在 Viae 重做 DEM、TPI、流域、河网等 GIS 生产管线。
- 不把 30 m 像元转成 SpatialNode/Agent。
- 不把所有变量重采样到 30 m；不虚增土壤/气候精度。
- 不将静态地理资产标记为已实现的动态生态状态。
- 不在本轮实现复杂自适应 LOD；数据分辨率与 Simulation LOD 分离。
- 不因接入 Xigu 而重写现有 DistanceEdge、路径、可达性或 Location 身份系统。

## 5. 未决事项与风险门禁

1. **Brookvale 身份映射**：在读取并核对 Viae Location/World 配置前，`brookvale-town-001` 仅是候选外部锚点 ID。
2. **模拟范围与流域范围**：314.1 km² 圆形模拟范围、bbox 存储范围、8.55 km² 核心流域是三个不同概念。
3. **多分辨率与 NoData**：250 m/900 m 网格有独立 Transform/尺寸和缺失值规则，必须保留源语义。
4. **静态数据与动态状态**：Seed 只提供初始化输入/边界条件，不代表 Ecology-only 或生态循环验收通过。
5. **数据包分发**：Viae 运行环境如何获得与校验外部资产需在 P0 定义；不得依赖开发机绝对路径。

## 6. 当前实现状态声明

截至本计划引用的 Viae 与 Xigu 提交：

- Xigu Environment Seed v2 已发布并登记；其发布核验属于 Xigu 侧结果。
- Viae 侧 Seed 导入、GridSpace、Loader 与 Ecology-only 初始化验收**尚未据此证明完成**。
- 本文冻结的是接入方向与分阶段验收，不声明任何 Viae 代码能力已实现。

## 7. 落地注记（2026-11-26，P0）

P0（数据契约与世界身份冻结）已落地，范围与偏差如下：

- **Seed 描述与冻结**：`config/worlds/brookvale-town-001/world.yaml` 新增可选
  `environment_seed` 节（schema：`src/vale/config/schema/environment_seed.py`），
  冻结 seed_id `environment-seed-v3`、10 个必需资产（含 SHA-256 与 size）、
  网格契约（CRS PROJ 串 + WKT 参数片段、668×666、30 m、Transform）、
  锚点、模拟范围/流域口径、来源与升级策略。真实 SHA-256 冻结前已对
  本机实际发布文件（Xigu 工作区）逐件复算核验一致（10/10）。
- **身份映射结论**：Viae 唯一世界 `brookvale-town-001`（溪谷镇）与 Xigu
  锚点 `brookvale-town-001（候选 6）` ID 级一致，锚点坐标
  104.126366°E / 35.875187°N（Albers -394804.54, 327448.73）经
  P0 核验后进入世界级契约（`anchor.world_ref` 必须等于 `world_id`，
  由 `seed_world_binding_errors` 核对）；两侧均无平行世界身份。
  过程性坐标在 Viae 既有生成身份（本地 64×40 过程网格）与 Albers
  668×666 网格之间**尚无几何映射**——那是 P1 显式映射的范畴，本节不隐含。
- **静态契约校验**：机制在 `src/vale/world/seed_contract.py`（可复用模块，
  数据集成边界，P2 Loader 复用；不依赖 GDAL/Rasterio）；CLI 入口
  `scripts/check_seed.py`（`--world` / `--contract` / `--cache-root`，
  退出码 0/1/2）。校验失败关闭：版本、哈希（manifest 与实际文件双重）、
  CRS、Transform、网格尺寸、NoData 语义、必需资产缺失均明确拒绝；
  manifest 中冻结清单外的资产（如 `watershed_legacy_nofix`）显式报告、
  不作通过条件。专项测试 `tests/test_seed_contract.py`（38 项，fixture 驱动）。
- **B+C 分发定位**：部署环境把包挂载到缓存根（环境变量 `VALE_SEED_CACHE`，
  缺省 `<仓库根>/data/seed-cache`），包内资产以 manifest 所在目录 +
  basename 解析（兼容整仓镜像与仅挂载包目录两种布局）。**待裁决**：该
  缓存根解析规则为老板 2026-11-26「有条件采纳」的临时实现，条件明示前
  不改语义；世界配置不含任何机器绝对路径。
- **与 §2/§P0 清单的偏差**：① 矢量资产（rivers）在真实 manifest 中不写
  `status` 键（惯例：仅非 active 资产显式标注），校验器按 active 处理并
  在报告中显式说明；② Xigu 侧正式 GitHub Release 标签尚未发布，
  `source.release` 暂为 null（发布后回填）；③ GridSpace/Loader/导入
  本身属 P1/P2，本节不声明完成（见 §6）。

## 8. 落地注记（2026-11-26，P2）

P2（Environment Seed Loader）已落地：真实数据包加载验收通过，范围与偏差如下。

- **实现位置**：`src/vale/world/seed_loader.py`（世界装配/数据集成边界，
  不进领域内部），复用 `world.seed_contract.validate_seed_package` 做静态
  契约校验，再按同一冻结契约复核**实际数据载荷**；输出只读
  `EnvironmentSeedView`（`grid` 为 mask 感知的 `GridSpace`、`rasters`
  只读数组视图、`vectors` 只读要素视图）。不写 `WorldState`、不导入领域。
- **拒绝口径（失败关闭）**：`SeedLoadError.code` 稳定——静态契约
  `seed_contract`、世界身份 `world_binding`、driver/波段数/dtype/尺寸/
  仿射/NoData/CRS（语义等值 + WKT 冻结参数片段）、掩膜有效像元数
  `mask_pixel_count`、流域面积/占比、矢量几何类型/要素数/外包范围。
  数值栅格保留源值（NoData 原样返回并提供 `nodata_count`），不填充、
  不重解释；掩膜资产的 `0` 按资产契约视为有效类值而非缺失。
- **真实包验收数字**（`VALE_SEED_CACHE=F:\viae_sim\Xigu-Ecology-Data\processed`，
  脚本 `.check/accept_p2_seed_loader.py`，无随机）：9 栅格 + 1 矢量；
  `sim_extent_mask` 有效像元 349,046（= 契约 `scope.pixel_count`）；
  watershed 9,503 像元 = 8.5527 km²（契约 8.55，占模拟范围 2.72%）；
  rivers 25 条 LineString、外包 `(-405503.04, 313286.41, -375867.97, 343550.68)`；
  DEM 视图与源文件逐像元一致。`watershed` 未被当作全域 Mask。
- **依赖偏差（老板 2026-11-26 裁决的落地调整）**：裁决为「新增 rasterio +
  fiona」。fiona 无 Python 3.14 预编译轮子（仅 sdist，需本机 GDAL 工具链），
  矢量侧改用 **pyogrio 0.13**（同为 GDAL/OGR 绑定，cp311-abi3 轮子，
  能力等价）；栅格侧 rasterio 1.5。`pyproject.toml` 已增
  `numpy / rasterio / pyogrio`。
- **本轮范围（老板裁决②）**：只加载已冻结 10 资产；SoilGrids 250 m 与
  CHELSA 900 m 未冻结、未接入，在视图 `unsupported_assets` 与 `notes`
  中显式报告，不静默丢弃。多分辨率 GridSpec 留待这两个数据集进入冻结
  清单时再按独立网格加载。
- **未接线（P3）**：Loader 尚未在 `build_world` 中调用——Environment 将其
  解释为自身状态属 P3；测试与入口不依赖真实数据包。
- **测试**：`tests/test_p2_seed_loader.py`（12 项，fixture 驱动：可重复
  加载、NoData 不当零、mask 决定范围、哈希/CRS/NoData/要素数/身份绑定
  失败关闭、未接入资产显式报告）。

## 9. 落地注记（2026-11-27，P3 首轮：静态场闭环）

三项口径按老板 2026-11-27 裁决执行：

| # | 事项 | 结论 |
|---|---|---|
| 1 | P3 首轮范围 | **静态场闭环**：Loader 接线 + 只读栅格场查询 + 环境查询契约；零 `WorldState` 变更、无每像元实体、不做动态演化 |
| 2 | 静态数据归属 | **world 旁挂只读视图**（不进 `WorldState`，可序列化/回放不受影响），Environment 经查询契约读取 |
| 3 | SpatialNode ↔ Cell | **本轮不映射**：本地 64×40 过程网格是合成拓扑，与 Albers 网格无既定几何映射；保持「映射必须显式」，`GridBinding` 仅保留 API |

- **接线**：`world/assembly.build_world` 在有 `environment_seed` 节时创建
  `LazyEnvironmentSeed`（`world.environment_seed_source`），**不在装配期读文件**；
  首次查询才加载（失败关闭 `SeedLoadError`），同一 world 复用视图。GDAL 依赖
  仅在首次查询时进入，无 seed 配置的世界不受影响。
- **查询契约**（`contracts/queries.EnvironmentQuery`，只读、不写状态）：
  `environment_seed(world)`、`in_sim_extent(x, y)`、`elevation_at`、
  `slope_at`、`aspect_at`、`land_cover_at`、`tpi_at(x, y, scale_m=300|1000|3000)`。
  坐标口径 = **Albers 地图坐标（米）**，不是本地过程网格坐标；缺资产 / Mask 外 /
  NoData 一律返回 `None`，不退回 0。`land_cover_at` 只返回 ESA 类别码，
  不解释为生物量或年龄结构。
- **仍未做（后续）**：动态演化（地形派生风险、植被/水文/土壤动态）、节点↔Cell
  显式映射、SoilGrids/CHELSA 接入、Loader 视图向域状态的具体转换口径。
- **测试**：`tests/test_p3_seed_field.py`（7 项：懒加载不读文件、Albers 坐标
  取值、NoData/Mask 外/网格外返回 None、真实零值保持 0、extent 判定、无配置
  返回 None、TPI 尺度校验、加载失败在查询期失败关闭）。

## 10. 落地注记（2026-11-28，P3 第二轮：节点↔Cell 显式登记）

老板 2026-11-28 裁决：P3 后续方向选「节点↔Cell 显式映射」，其余按建议
（风险派生先只读诊断、E3 只并行骨架、动态初始状态单独立项、G1 作为风险
派生前置）。

- **口径**：登记式绑定，不用换算公式。本地 64×40 过程网格是合成拓扑，
  与 Albers 668×666 网格无可推导几何关系，坐标必须显式给出。
- **配置**：`world.yaml` 可选 `environment_mapping.nodes: [{node, x, y}]`，
  坐标为 Albers 米。Schema：`src/vale/config/schema/environment_mapping.py`
  （未知键、同节点重复登记、非有限数加载即报错）。
- **装配**：`src/vale/world/seed_mapping.py` 在 `build_world` 中执行，
  校验「节点已登记于 spatial-units」与「坐标在网格界内」，任一不符抛
  `ValueError`；结果挂 `world.grid_binding`（`GridBinding`，单像元/节点），
  不写 `WorldState`、不产生节点/边/可达性、不读栅格数据。
- **查询**（`EnvironmentQuery`）：`cell_of(node)`、`in_sim_extent_node(node)`、
  `elevation_at_node(node)`。Mask 一致性在查询层判定——Mask 外的绑定允许
  存在（装配只保证界内），但上述查询返回 `None` / `False`。
- **缺省零影响**：`world.yaml` 未填 `environment_mapping` 时 `grid_binding`
  不存在，查询一律 `None`/`False`，既有行为不变。
- **待输入**：真实节点的 Albers 坐标来源（人工标定或生成器输出）与数据
  尚未提供，故 `world.yaml` 本轮不启用映射；机制已就绪，坐标属内容层。
- **测试**：`tests/test_p3_node_mapping.py`（8 项：绑定与取值、越界/未知节点/
  缺网格契约/重复登记四类失败关闭、无映射零影响、Mask 外绑定查询为 None、
  装配期不读数据）。

## 11. 落地注记（2026-11-30，P3 第三轮：生成器输出节点坐标）

老板 2026-11-30 裁决：**Seed 只是参考数据库**，世界生成仍由本项目生成器
决定；坐标生成采用「类型分区 + 顺序栅格 + 软参考」，产物随生成结果携带，
另导出 `.check/` 验收快照（不入库），报告仅汇总。

- **生成器自主**：`generate_xigu_town` 的节点、地形、聚落、路网逻辑不变；
  仅当调用方传入 Environment Seed 只读视图时，额外输出
  `environment_mapping`（`XiguGenerationResult` 字段），否则为 `None`
  （既有基线与测试零变化）。
- **选点规则**（`src/vale/world/georef.py`）：以冻结锚点为原点，
  切比雪夫半径分圈（核心圈=聚落、外环=山地点）、方位分扇区（东=田块、
  北=资源点、西=水域、南=溢出）；扇区内全序 = 软参考得分 → 半径 → 行 →
  列。软参考 = WorldCover 类别贴合度加分 − 归一化坡度惩罚，**只加分、
  不否决**；无覆盖/坡度图层时退化为纯登记。硬约束仅两条：落在
  `sim_extent_mask` 有效像元内、节点间距 ≥ `min_spacing_cells`。
- **不失败**：扇区候选耗尽时按固定顺序回退（溢出扇区 → 核心/东/北/西），
  最终回退全网格最近候选；只有有效像元不足以容纳节点（实际不可能）才报错。
- **参数**（临时值，待长期方案复核 `[调参]`）：核心圈 8 格、外环 24 格、
  最小间距 2 格、坡度惩罚 0.5、覆盖加分 0.5；见 `GeorefParams`。
  （2026-11-30 老板裁决扩圈：6 → 8 格，聚落节点全部落核心圈。）
- **语义覆盖**（2026-11-30 裁决）：节点属性 `geo_sector` 优先于类型默认分区
  （合法值 CORE/FIELD/RESOURCE/WATER/MOUNTAIN/OVERFLOW，非法即报错）；
  `settlement.GEO_SECTOR_OVERRIDES` 目前把 `mountain_shrine` 标为
  `MOUNTAIN`，软参考也改用山地贴合度。
- **只读与游标修复**（2026-11-30）：`RasterLayer` / `VectorLayer` /
  `EnvironmentSeedView` 冻结字段，`rasters` / `vectors` / 矢量 `attributes`
  用 `MappingProxyType`，`RasterLayer.values` 返回只读副本（改副本不污染视图）；
  georef 游标键改为「偏好键 + 扇区」（与候选列表身份同源），回退链去重，
  避免覆盖节点与同偏好类型节点各自重扫同一数组。门禁见
  `test_p2_seed_loader.py::test_readonly_view_is_deeply_immutable` 与
  `test_p3_georef.py` 的游标身份/回退链用例。
- **真实包验收**（seed 20261118，`.check/accept_p3_georef.py`）：86 个节点
  全部落位、无重复、全部在 `sim_extent_mask` 内、间距达标；扇区分布
  CORE 47 / FIELD 24 / WATER 7 / RESOURCE 5 / MOUNTAIN 3，**回退 0**；
  锚点像元 (333, 333)。快照 `.check/env-mapping-20261118.json` 供抽查。
- **注意**：扇区方位是解释性约定（东田、北林、西水、外环山），不追求
  与真实地理一致；软参考只影响同扇区内的候选次序。
- **测试**：`tests/test_p3_georef.py`（8 项：确定性、唯一/有效/间距、
  核心圈聚落、软参考偏好、坡度惩罚、锚点越界、生成集成与缺锚点报错）。
