# E3 短设计：ecology 独立运行档案与植被动态（Environment 侧）

> [单镇首版](../../00-overview.md) · 正式运行已启用 vegetation 和 wildlife_population，并完成无人十年、春旱与恢复对照。模型内的收支验证不等于现实生态标定。

---

> **阶段记录**：**已实现（2026-12-07），待验收**——§9 七项已裁决、按 §10 落点清单实现完成，落地与偏差见 §11；验收口径见 §8（`.check/accept_e3_ecology_profile.py`，seed 20261118、720 tick）。
> 依据：ADR 010 §2.3（生态双域所有权、资源池过渡）、§2.4（人文排除）、§2.5（生态完整性与记账边界）；ADR 011 §2.3（Cell≠SpatialNode）、§2.4（多分辨率原生语义、规则 4「不得把 WorldCover 类别直接当生物量」）、§2.7（地点身份）、§3 P3（Environment 动态模型）；任务书 §三 E3 及 2026-11-25 修订注记（P3 衔接三项须一并裁决）；[wildlife/01](../wildlife/01-xigu-ecology-seed-integration.md)（EX-0 消费映射与证据等级铁律）；[06-vegetation/](06-vegetation/00-overview.md)（既有植被规划，本档将其落为 E3 实现口径）；[kernel/lod/00-overview](../kernel/lod/00-overview.md)（E2 域适配 deferred 归 E3/E4）。
> 编号说明：本文件与 [01-xigu-environment-seed-integration.md](01-xigu-environment-seed-integration.md) 同属**阶段计划文档**，编号独立于子系统目录（02-climate…08-hazards）；子系统设计落在 06-vegetation/ 树，本档裁决后其状态标注随之回写。

## 1. 范围

**交付物**（本档获批后实现）：

1. `assembly.py` 新增 **`ecology_modules(seed)` profile**：Climate + Ecology + Wildlife + 植被动态模块，**不注册、不导入任何 `domains/society` 模块（含传递导入）**；
2. **植被动态机制**（机制入 `src/vale/domains/environment/`，数值外置 `config/`）：斑块级生物量、生长（初级生产）、繁殖扩散、演替、退化与恢复；
3. 新事件的可读渲染 + 回放投影；架构门禁（ecology 路径无 society 导入）。

**非目标（显式排除）**：

- 动物个体、种群与跨域摄食（E4）；分解者、营养循环、食物网闭环（E5）；
- 人文域的任何注册或导入（ADR 010 §2.4）；人文改造反向改变覆盖/环境状态（STATUS 待裁 3，属动态演化，本轮不做）；
- 第二套 World / 时钟 / 事件流 / 空间图 / 随机系统 / 回放引擎（复用既有内核，ADR 010 §2.4）；
- occurrences 空间落格消费（wildlife/01 §6：依赖 P1 GridSpace，属 E4 落格消费）；
- 改造既有 Wildlife 池、物种类合并（EX-0 裁决否决项，留 E4）。

## 2. ecology profile

- **模块清单**：`[ClimateModule(rng=Random(seed)), EcologyModule(), WildlifeModule(), VegetationModule()]`；调度顺序由既有 phase 声明决定（NATURAL 1 → ECOLOGY 2 → WILDLIFE 3），不新开 phase。
- **植被机制载体**：`src/vale/domains/environment/` 下新模块 `vegetation`（`name="vegetation"`、`PHASE_ECOLOGY`、`depends_on=["climate", "ecology"]`），与 `EcologyModule`（池所有者）并列——池与斑块两种过渡期机制分属两个模块，职责不混。备选是并入 `EcologyModule.step`，但会把「池引导再生」与「斑块动态」耦在同一函数，不利 E4/E5 扩展，**建议独立模块**。
- **装配**：复用 `build_world`（LOD 按配置装配、`environment_seed` 延迟加载壳、`grid_binding` 登记均不感知 profile）；profile 只是模块清单差异，**不是第二个世界身份**（ADR 011 §2.7）。
- **门禁**：架构闸新增 **gate 15**——`ecology_modules` 模块闭包的导入图无 `vale.domains.society`（含传递），静态检查复用 gate 13 的内核中立模式（`tests/test_p8_architecture_gates.py`）。
- **世界配置来源**：见 §9 待裁 3（建议复用 `brookvale-town-001` 身份：P0 已核验锚点映射、两线 Seed 契约齐备、生成器已可产出带 Albers 坐标的节点）。

## 3. 植被动态机制（Environment 侧）

### 3.1 空间单元与状态

- **斑块（patch）是植被状态的空间单元**：聚合若干 30 m 像元的群落单元，不是 SpatialNode、不是每像元实体（ADR 011 §2.3）；混合表达依据见 §5.3。
- `EnvironmentState` 新增 `vegetation_patches: dict[patch_id, VegetationPatchState]`：

| 字段 | 类型 | 语义 |
|---|---|---|
| patch_id | str | 斑块身份（转换口径见 §5.2） |
| community_type | enum | 群落类型（裸地 / 草本 / 灌木 / 针叶林 / 阔叶林，对齐 06-vegetation 类型枚举） |
| biomass | float ≥ 0 | 斑块干物质量（kg），全机制唯一计价物 |
| cover | float 0–1 | 植被覆盖度（biomass 派生量，06-vegetation §3） |
| degradation_state | enum | 正常 / 轻度退化 / 重度退化 / 耗尽（06-vegetation regeneration.md §4.4） |
| litter | float ≥ 0 | 凋落物累积量（kg，E5 分解输入，本阶段只累积） |
| area_px | int | 像元数（面积 = ×900 m²，承载封顶用） |

### 3.2 生长（初级生产）

- 每 tick 每斑块：`growth = base_growth_per_day[community_type] × climate × water × soil × stress × carrying_headroom`，各因子只读 `EnvironmentQuery` / `ClimateSnapshot` 既有状态（季节权重、温度响应、旱情态、`water_level_ratio`、斑块所在像元静态 `soil_fertility` 均值）。
- **声明外部输入 = 初级生产**（光合固定，ADR 010 §2.5.7 记账边界的唯一入项）；承载封顶 = `max_biomass_per_m2 × area`，封顶后 growth 趋零（不写负值）。
- 因子曲线参数全部入白名单（§7）；SoilGrids 土壤数据未接入（P2 裁决显式报告），土壤因子暂用静态生成值 `soil_fertility`，CHELSA 气候态同理不接——**已接入数据用 Seed，未接入数据用既有配置，不混装、不虚增精度**。

### 3.3 繁殖与演替

- **繁殖**：成熟斑块（biomass ≥ 繁殖阈值）按 `seed_output_coefficient × biomass` 产种，扩散至**确定性邻接序**（按 patch_id 排序的邻接斑块集，聚合时一并冻结邻接表）内承载有余的斑块，定殖量受目标承载余量夹取；**首版零随机**（见 §3.6）。
- **演替**：biomass 持续 ≥ 阈值且维持 ≥ S tick → 类型上迁（草本→灌木→针/阔叶林；针阔由初始类型锚定，不随机切换）；低于退化阈值 → 下迁。迁移即写 `vegetation_succession` 事件（cause 记 sustained/decline）。反向恢复慢于正向退化（06-vegetation §4.5 口径：恢复需连续满足条件，退化可即时判定）。

### 3.4 退化与恢复

- E3 生态档**无采集者**：退化驱动 = 环境胁迫（旱情态 × 水位档 × 季节），按 06-vegetation regeneration.md §4.3–4.5 的压力累积/阈值迁移口径实现，压力源常数化（采集压力项留给 E4 动物啃食与人文回归接入，接口为显式意图入口，非直写状态）。
- 恢复：胁迫解除（连续 N tick 因子回到正常带）后逐级回升，生成 `vegetation_recovered`。

### 3.5 记账与守恒

- **每斑块守恒式**：`biomass(t) = biomass(0) + Σgrowth − Σlitter − Σrespiration`；`litter` 转入斑块凋落物字段（E5 分解消费，本阶段无界累积量级为数千 kg/斑块/40 年，float 无压力，不设上限——上限属 E5 分解速率问题，不在 E3 预设）。
- **呼吸损耗** = `respiration_rate × biomass`，显式写事件，不静默蒸发（ADR 010 §2.5.7）。
- 守恒断言进验收脚本与专项测试（§8）；E4 摄食、人文采集加入后扩充同一等式，不开新账本。

### 3.6 确定性

首版全确定性：无随机 draw，同 seed 同事件流由构造保证（繁殖扩散顺序、演替判定均为确定性序）。若后续引入概率（发芽率），必须 seeded `Random` 注入并登记契约，禁止系统熵。

### 3.7 LOD 适配（E2 域接入的最小口径）

- 植被模块经 `LodManager.tier_of(subject)`（主体经 `LodManager.register(domain="environment", subject_id=patch_id)` 登记，E2 规范的域适配边界）读档位：`normal` = 逐 tick 全量结算；`fine`/`coarse` 首版行为 = 同 normal（**档位不改变域规则语义**，E2 规范：LOD 只改计算表示）。
- coarse 降频/聚合结算**登记 deferred**（E6 前补转换守恒对账），不在 E3 提前实现；uniform 缺省 normal 不受影响。

## 4. 与既有机制的衔接

### 4.1 资源池过渡（ADR 010 §2.3）

- **池机制零改动**：full / base_town / viz profile 现状与全部基线不变。
- ecology profile 内：植被类池照常引导与再生（无采集者，存量将封顶——这是池机制的合法行为，不是缺陷）；植被斑块作为对等新机制并行运行。
- **池 ↔ 斑块映射不建**（firewood 池 ↔ 林地斑块生物量派生等）：池保留可用、不成为永久替代的过渡姿态；映射口径留人文回归/E4 裁决。采集结算路径不动。

### 4.2 田块与河段

- 田块（`field_growth` / `fertility_factor`）机制不动；ecology profile 无农事写入者，田块长势保持引导值，符合「田地生态归 Environment 所有、与是否有人使用无关」（ADR 010 §2.3）。
- 河段水生植被、河岸缓冲效应不在 E3（依赖矢量河段消费，留 E4/E5）。

### 4.3 Wildlife 初始形态（任务书待裁 3）

- **A（建议）**：池占位 = 现状 `WildlifeModule` 原样进 ecology profile（鱼/猎物池引导+再生，无个体无行为）。种群机制整体属 E4；B 形态的 D 级假设参数按 EX-0 裁决应**随 E4 短文档逐项拍板**，不在 E3 提前引入。
- **B**：最小种群骨架（EX-0 鸟目录 5 种 + D 级参数清单逐项拍板）——量级大、越权，建议否决于 E3、移交 E4。

## 5. P3 衔接：初始状态来源与转换口径（任务书修订注记，须一并裁决）

### 5.1 环境初始状态来源（三选一）

- **A（建议）：结构来自 Seed，数值来自配置白名单**。WorldCover 类别经映射表成为斑块群落类型（结构事实）；初始 biomass / cover = 配置数值。依据：EX-0 裁决「initial_state.quantity_value 全 NULL，不得用推测值填充」——**数值必须显式来源**，唯一合法来源是老板白名单；类别→群落类型是结构映射，不违反 ADR 011 §2.4 规则 4（该规则禁的是「Tree cover 直接当生物量/年龄/群落结构」，不禁类别作群落类型的初判）。
- **B：纯配置生成**。沿用生成器目录模式（`generate_xigu_town` 产植被分区目录，类比 `resources` 目录）；Seed 仅运行期查询参考，不进初始状态。与 P3 三轮「Seed 仅参考数据库」最一致，但放弃了已冻结的结构数据，斑块与真实地理脱钩。
- **C：结构来自 Seed + 数值留零**。零生物量开局全靠生长累积：最保守，但前数季无产出，E5 端到端营养链验收困难，且与「开局即有既有群落」的世界叙事不符。

### 5.2 转换口径（方案 A 细化；一次性、装配期）

`sim_extent_mask` 内 WorldCover →（类别映射表，配置白名单）→ 连通域聚合 + 最小像元数过滤（聚合参数白名单，斑块数量目标 20–60，防事件流膨胀）→ 斑块目录（含邻接表冻结）→ 逐块写 `vegetation_patch_initialized` 事件（对齐 `resource_pool_initialized` 模式，载荷含全量字段）→ **此后 Environment 独立演化，Seed 不再参与状态**（ADR 011 §2.5：Seed 只是初始化输入；运行期查询作边界条件是否启用另行裁决）。NoData / Mask 外像元不进斑块（不当零，失败关闭口径延续 P2）。

### 5.3 混合表达依据

| 变量 | 表达 | 依据 |
|---|---|---|
| 植被群落/生物量 | 斑块（聚合单元） | ADR 011 §2.3（Cell≠SpatialNode、防 349k 实体）；E2 coarse 聚合合法且档位转换须守恒（状态连续不变量）——斑块粒度是 LOD 可表达的最小自治单元 |
| 田块生态 | 既有 SpatialNode 机制 | P2/P3 已裁决的登记式绑定；`field_growth` 既有所有权 |
| 河段 | 矢量资产（运行期只读） | ADR 011 §2.4 河段独立契约；动态消费留 E4/E5 |
| 地形/覆盖等静态场 | 30 m 像元（world 旁挂只读视图） | P3 首轮裁决「静态数据放 world 旁挂视图，不进 WorldState」 |
| 土壤/气候态 | 未接入，显式报告 | P2 裁决②；不虚增精度 |

## 6. 事件清单与观察 / 回放

| 事件 | 载荷要点 | 频率 |
|---|---|---|
| `vegetation_patch_initialized` | patch_id、community_type、biomass、cover、area_px、degradation_state、litter=0 | 每斑块一次（引导） |
| `vegetation_grown` | patch_id、amount、stock_before/after、factor 分解（climate/water/soil/stress） | 每 tick 每斑块（amount>0 时） |
| `vegetation_litter_fallen` | patch_id、litter_amount、respiration_amount、biomass_after、litter_after | 每 tick 每斑块（有损耗时） |
| `vegetation_degraded` / `vegetation_recovered` | patch_id、from、to、驱动摘要 | 状态迁移时 |
| `vegetation_succession` | patch_id、from_type、to_type、cause（sustained/decline）、biomass | 类型迁移时 |
| `vegetation_colonized` | source_patch、target_patch、amount、target_biomass_after | 繁殖扩散时 |

- **渲染**：`observability/render.py` elif 链各配一个 `_render_*`，缺字段降级（degraded reason），永不抛出；专项测试覆盖坏载荷。
- **回放**：`EnvironmentProjection` 增 `_on_<event>` 处理器（有状态语义的全部七类事件），`pytest -k replay` 保持绿。
- **量级估算**：60 斑块 × 720 tick × ~2 条 ≈ 8.6 万条，与既有 `resource_regenerated` 每池每 tick 同数量级，事件流可承受；若实测膨胀再议摘要节律（改口径须回本档）。

## 7. 数值口径（白名单，任务书待裁 4）

- **位置**：`config/worlds/brookvale-town-001/natural-params.yaml` 新节 `vegetation:`（若 §9 待裁 3 选复用身份）；schema 进 `src/vale/config/schema/natural_params.py`。**无该节 → 植被模块不注册**（ecology profile 退化为 Climate+Ecology+Wildlife，缺省能跑）；坏值（负生长率、阈值倒序、空类型表）启动即报错。
- **首轮建议值随实现轮的 YAML 给出，逐项 `[调参]` 标注来源**，验收通过后白名单定稿；本档只冻结**键清单**（老板据此看白名单规模）：

| 键组 | 内容 |
|---|---|
| 类型表 | community_type 枚举、每类型 base_growth_per_day、max_biomass_per_m2、繁殖阈值/系数 |
| 因子曲线 | 季节权重、温度响应区间、旱情态×水位→胁迫系数、土壤线性系数、退化/恢复阈值与滞后期 |
| 演替 | 各迁移边的 biomass 阈值 + sustained tick、反向恢复滞回 |
| 枯落 | litter_rate、respiration_rate |
| 聚合 | 类别映射表、最小像元数、斑块数上限、邻接定义 |

## 8. 验收口径（tick N 选项）

- **N 选项**：**A 720（2 年，建议）**——对齐既有 2 年基线口径，完整两轮四季，生长/退化/恢复均可观察 / B 1440（4 年，演替迁移更充分）/ C 360（1 年最小闭环）。
- `.check/accept_e3_ecology_profile.py`（固定 seed 20261118）：推进 ≥ N tick，`agent_error == 0`；断言——全部斑块有 init 事件；生长事件覆盖四季；≥ 1 次演替迁移**或**退化-恢复闭环；**守恒**（§3.5 等式逐块成立）；全状态非负；同 seed 二次运行事件流一致；`rebuild_state` 后植被状态与终局一致。
- 专项测试（机制层）：可行性、边界（封顶/零增长/耗尽）、坏配置启动报错、渲染降级、回放投影。
- gate 15（无 society 导入）；既有 profile 全量回归基线不变。

## 9. 裁决记录（2026-12-07，老板「全按你建议」）

1. **初始状态来源**（§5.1）：**已裁 A**——结构来自 Seed + 数值白名单。
2. **tick N**（§8）：**已裁 720**（2 年）。
3. **ecology profile 世界配置来源**（任务书待裁 2）：**已裁复用 `brookvale-town-001`** 身份。
4. **Wildlife 初始形态**（任务书待裁 3）：**已裁 A 池占位**（最小种群骨架随 E4）。
5. **数值白名单**（任务书待裁 4）：**已裁流程**——首轮建议值随实现轮逐项拍板；D 级假设数值（源自 EX-0 关系/推导）逐项拍板不批量通过。
6. **枯落物状态持有**（§3.5）：**已裁持有**为斑块状态字段（E5 分解对账有据）。
7. **LOD 域适配首版口径**（§3.7）：**已裁三档行为相同**、coarse 降频登记 deferred。

## 10. 实现落点清单（获批后按此落码）

| 改动 | 文件 |
|---|---|
| 植被模块（机制） | `src/vale/domains/environment/` 下新增 `vegetation` 模块（文件落地时创建） |
| 状态字段 | `src/vale/domains/environment/state.py`（`VegetationPatchState` + `vegetation_patches`） |
| 回放投影 | `src/vale/domains/environment/projection.py`（七类 `_on_*`） |
| 渲染 | `src/vale/observability/render.py`（七类 `_render_*`） |
| profile | `src/vale/world/assembly.py`（`ecology_modules`） |
| 数值与 schema | `config/worlds/brookvale-town-001/natural-params.yaml` + `src/vale/config/schema/natural_params.py` |
| 转换器（§5.2，若选 A） | `src/vale/world/`（数据集成边界，类比 seed_mapping；Environment 不依赖 GDAL） |
| 门禁 | `tests/test_p8_architecture_gates.py`（gate 15） |
| 专项测试 | `tests/` 下新增植被专项测试（暂名 `test_e3_vegetation`） |
| 文档回写 | 06-vegetation/ 状态标注、`docs/design/audits/ecology-foundation/` 状态所有权表与依赖图（任务书 E3 第 6 项）、README |

## 11. 落地注记（2026-12-07，实现轮）

按 §10 落点清单实现完成，落地口径与偏差如下：

- **模块**：`domains/environment/vegetation.py`（`name="vegetation"`、`PHASE_ECOLOGY`、`depends_on=["climate","ecology"]`）；`assembly.ecology_modules(seed, config)` 按 `natural_params.vegetation` 有无决定是否注册植被模块（核心三模块恒在，零 society 注册/导入）。
- **状态**：`EnvironmentState.vegetation_patches`（`VegetationPatchState` 含 `patch_id/community_type/biomass/cover/degradation_state/litter/area_px/neighbors`）。**偏差**：`neighbors` 作为装配期冻结的邻接表存于状态（只读结构字段），便于回放与确定性扩散，不另建目录文件。
- **数值**：`natural-params.yaml` 新增 `vegetation` 节（五组键，首轮值逐项 `[调参]` 待拍板）；schema 在 `src/vale/config/schema/natural_params.py`。**偏差**：`litter_rate` / `respiration_rate` 实现为**按类型**表（文档 §7 只列键名）——草本周转与森林百分年级差 1–2 个数量级，单一全局标量无法同时满足「森林稳定、草本演替」；文档已把 §7 键组注释为按类型。**标定说明**：上迁阈值按各类型平衡生物量比（生长−枯落/呼吸平衡点）标定（`[调参][临时值]`）——首轮 0.75 时平衡比约 0.62/0.39，演替永不触发；调为 0.55/0.35 后 720 tick 实测演替 28 次，仍待老板逐项拍板。
- **转换器**：`world/vegetation_seed.py`（`build_vegetation_catalog`，装配期一次性；类别映射 / 连通域聚合 / 最小像元过滤 / 斑块上限 / 邻接冻结），环境域不导入；实测 `min_pixels=500` → 49 斑块（目标 20–60）。斑块身份 `veg-{初始WorldCover类:03d}-{扫描序:03d}`，初始类即森林演替锚。
- **事件**：七类按 §6 落地；`vegetation_grown` 额外携带 `cover`（派生量入事件以支持纯事件回放），`vegetation_colonized` 额外携带 `source_cover_after/target_cover_after`；`vegetation_litter_fallen` 不另记 `biomass_before`（`biomass_after + litter_amount + respiration_amount` 可逆）。
- **LOD**：斑块经 `LodManager.register(domain="environment", subject_id=patch_id)` 登记；三档同行为，coarse 降频 deferred（E6 前）。
- **测试**：`tests/test_e3_vegetation.py`（9 项）、gate 15（`tests/test_p8_architecture_gates.py`）、验收脚本 `.check/accept_e3_ecology_profile.py`（seed 20261118、720 tick，含二次运行一致性与 `rebuild_state` 对账）。
- **未落地（显式登记）**：采集压力接口（E4/人文）、分解与营养循环（E5）、河段水生植被（E4/E5）、coarse 降频与转换守恒对账（E6 前）、池 ↔ 斑块映射（人文回归/E4 裁决）。
