# E4 短设计：动物种群与行为（Wildlife 侧）

> [单镇首版](../../00-overview.md) · 正式六十年运行已产生繁殖、成熟、死亡、迁移、扩散、摄食和捕食事件。未启用种群模块的轻量模拟不能提供同等证据。

---

> **阶段记录**：**待裁决**——E4 开工前短设计，提出模型口径、跨域摄食契约、数值键清单与待裁选项；获批后按 §10 落码。E4 不在既有任一 profile 生效，仅 ecology profile 新增种群模块；full / base_town / viz 的鱼/猎物池与全部基线保持原样（任务书 E4 第 5 项）。
> 依据：[ADR 010](../../decisions/010-ecology-foundation-and-simulation-lod.md) §2.3（生态双域所有权、跨域关系契约化）、§2.5（生态完整性、能量与物质记账边界）、§3.3/§4；[ADR 011](../../decisions/011-xigu-geospatial-seed-and-grid-space.md) §2.3（Cell≠SpatialNode）、§2.4（多分辨率原生语义）；[EX-0 短文档](01-xigu-ecology-seed-integration.md)（证据等级铁律、EX-2 随 E4、D 级假设逐项拍板、否决改造现有池）；[E3 短文档](../environment/02-ecology-profile-and-vegetation.md)（斑块状态、事件/回放/守恒模式与跨域摄食预留）；[LOD 规范](../kernel/lod/00-overview.md)（域适配边界）；[wildlife/00-overview](00-overview.md)、[fish-and-birds](fish-and-birds.md)、[game](game.md)、[dangerous-animals](dangerous-animals.md)（既有规划口径）；任务书 `.ai/TASKS/Ecology-task01-2026-11-22.md` §三 E4。

## 1. 范围

**交付物**（获批后实现）：

1. ecology profile 新增 `wildlife_population` 模块（机制入 `src/vale/domains/wildlife/`）：鸟类的聚合种群与年龄组、能量收支、繁殖/死亡/迁徙、确定性觅食与邻域扩散、捕食（伯劳→雀类）；
2. **跨域摄食契约**：Wildlife 表达取食意图，Environment（`domains/environment/vegetation`）校验并结算斑块生物量减少并写事件；Wildlife 只结算自身能量与数量（ADR 010 §2.3）；
3. Seed 生态数据线的**运行时消费（EX-2）**：物种结构（5 鸟 + 食性）来自已冻结的 Ecology Seed v1；数值来自配置白名单（D 级假设逐项拍板）；
4. 新事件的可读渲染 + 回放投影；守恒断言与专项测试。

**非目标（显式排除）**：

- 分解、尸体/排泄物进入凋落物、养分回输、完整食物网闭环（E5）；
- 昆虫猎物链（`FG_INSECT_PREY`）的运行时消费（E5；E4 捕食只走已建模鸟种之间的转移）；
- occurrences 空间落格消费（依赖落格与生境栅格，留后续）；
- 人文域注册/导入；人类捕猎路径改造（full profile 原样）；
- 鱼/猎物池升级为种群、物种类合并（EX-0 否决项；映射留后续裁决）；
- 第二套 World / 时钟 / 事件流 / 随机系统 / 回放引擎（ADR 010 §2.4）。

## 2. 模块与编排

- **新模块**：`domains/wildlife/population.py`，`name="wildlife_population"`、`PHASE_WILDLIFE=3`、`depends_on=["climate","ecology","wildlife"]`。
  - 同 phase 内依赖声明保证顺序：池引导（`wildlife`）先于种群；植被（`ecology` 阶段 2）当 tick 已完成生长/损耗，种群读取的是本 tick 收盘状态。
  - 仅 `ecology_modules` 在**同时具备** `ecology_seed` 与 `wildlife` 配置节时注册；缺任一 → 不注册（ecology profile 退化为「气候+生态+池+植被」，缺省能跑）。
- **既有 `WildlifeModule` 零改动**：所有 profile 的鱼/猎物池引导、再生、捕获路径与基线不变；新种群机制与池**并存**，互不直写。
- **确定性**：种群单元按 `(patch_id, species_id)` 全序结算；摄食、扩散、捕食均为确定性阈值规则，首版零随机；若后续引入概率（捕食成功率），必须 seeded `Random` 注入并登记契约。

## 3. 动物模型（Wildlife 侧）

### 3.1 空间单元与状态

- **种群单元 = 植被斑块 × 物种**（鸟种）。理由：E3 斑块是 Environment 可表达的自治生境单元（含类型/生物量/面积/冻结邻接），直接作为栖息地，避免再造节点↔斑块几何映射；Cell 不建实体（ADR 011 §2.3）。
- `WildlifeState` 新增 `populations: dict[unit_id, BirdPopulationState]`，`unit_id = "{patch_id}:{species_id}"`：

| 字段 | 类型 | 语义 |
|---|---|---|
| unit_id / patch_id / species_id | str | 单元身份（静态） |
| adults | int ≥ 0 | 成体数量 |
| juveniles | int ≥ 0 | 幼体数量 |
| age_progress | float 0–1 | 当前幼体群向成体成熟进度（确定性累积） |
| energy_ratio | float 0–1 | 平均能量储备（摄食补、消耗扣；阈值触发死亡/繁殖） |
| activity_state | enum | active / breeding / migrating / absent |
| last_change_tick | int | 最近一次数量或状态变更（审计用） |

- **年龄结构**用「成体 / 幼体两桶 + 成熟进度」表达，不建逐个体；这是 ADR 010 §2.3「age structure」的最小可表达形式（见 §9 待裁 1）。
- 物种目录是**静态内容**（不逐 tick 存状态）：由 Seed 转换器产出，运行时只读。

### 3.2 生活史与能量

- **摄食**：每 tick 需求 `demand_kg = adults × intake_kg_per_day[species] × season_factor + juveniles × intake × juvenile_ratio`；经 §4 契约向所在斑块取食，获批量 `granted_kg`；能量比 `energy_ratio += granted_kg × energy_per_kg / (adults+juveniles)`，封顶 1；未获批部分按饥饿处理。
- **消耗**：每 tick `energy_ratio -= basal_loss_per_day[species]`（含活动/体温），下限 0；`energy_ratio` 为 0 且连续 `starvation_ticks` → 死亡（`cause="starvation"`）。
- **繁殖**：繁殖季（配置日历）且 `energy_ratio ≥ breeding_energy_threshold` 且成体数 ≥ 最小配对规模 → 按 `offspring_per_brood[species]` 产出幼体并扣减能量；受**密度因子**（当前数量/承载）抑制，越接近承载出生越少。
- **成熟/死亡**：`age_progress` 每 tick 增加 `1/maturity_ticks`，满 1 时幼体转成体；自然死亡按 `mortality_rate_by_season` 的确定性折算（阈值化：累计比例跨 1 记一次，避免浮点随机）。**首版不引入随机死亡**，概率以「累计计数器」实现确定性等价。
- **能量记账边界**：摄入以 Environment 实际减少的生物量为唯一来源（配对事件）；死亡尸体与排泄物**不进入** E3 凋落物/养分（E5 接入），在事件中显式记为损耗边界，不静默蒸发（ADR 010 §2.5.7）。

### 3.3 行为（确定性）

- **饮水**：只读 `EnvironmentQuery` 的 `water_level_ratio` 阈值——低于阈值时提高消耗系数/死亡率（简化假设：鸟饮水量相对水源容量可忽略，**不写水源库存**；写入契约留给人文取水）。
- **邻域扩散**：当所在斑块 `carrying - 当前数量 ≤ 0` 或 `energy_ratio` 低于阈值时，按 E3 冻结的邻接表（patch_id 升序）向承载有余的邻斑扩散，数量受目标余量夹取；成对事件记录源/目标。
- **迁徙**：鸟种按配置日历「迁入/迁出」模拟范围（`activity_state=migrating/absent`）；迁出个体离开模拟范围（数量记入迁出池，事件显式记录），迁入按配置存活比例返回；迁徙期不摄食（显式假设）。
  - 首版不做逐 tick 路径寻路与昼夜节律（`00-overview` §2 亦规定第一版只做季节）。
- **捕食**：伯劳（predator）→ 雀类（prey）同斑块/邻斑的确定性捕食：每次成功捕食转移 `count` 只与对应生物量/能量，写 `wildlife_predated`；受 `max_prey_per_tick` 限制。昆虫链与多级食物网留 E5。

### 3.4 承载与竞争

- 每斑块物种承载 `capacity = area_ha × capacity_per_ha[species] × habitat_suitability[community_type]`。
- 出生率随 `population/capacity` 线性衰减（密度因子）；超出承载不直接致死，而通过能量消耗加剧 + 扩散缓解；捕食与竞争（同资源斑块多物种共享摄食额度）在动物侧结算，Environment 只对每次取食做余额校验。

### 3.5 LOD 适配

- 种群单元经 `LodManager.register(domain="wildlife", subject_id=unit_id)` 登记；`normal` 逐 tick 全量，`fine`/`coarse` **首版行为同 normal**（档位不改变域规则语义）；coarse 降频/聚合结算登记 deferred（E6 前）。

## 4. 跨域摄食契约（ADR 010 §2.3）

- 新增 `contracts/impacts.py` → `ForageImpact.forage(world, patch_id, requested_kg, *, species_id)`：**只路由**，调用 Environment 所有者函数 `domains.environment.vegetation.apply_forage(...)`，返回实际获批 kg。
- Environment 侧 `apply_forage`：校验斑块存在、余量非负，扣减 `biomass`、同步 `cover`，写 **`vegetation_foraged`** 事件（`patch_id/species/amount/stock_before/stock_after/litter_after`）。
- **守恒式扩充**（E3 §3.5 既定口径）：`biomass = 初始 + Σgrowth − Σlitter − Σrespiration − Σforaged`（+ 定殖转移）。验收脚本与专项测试同步扩充。
- **单向流动**：Wildlife 不写 `vegetation_patches`；Environment 不写 `populations`。架构闸沿用 gate 02（跨域写登记）与 gate 03（契约不写状态），并扩展 gate 16：ecology profile 的 Environment↔Wildlife 无跨域直写（静态扫描）。

## 5. 与 Seed、既有池和 E3 的衔接

- **EX-2 结构消费**：装配期由 `world/ecology_seed.py`（数据集成边界，复用 EX-0 已校验的包）读取 `taxa`（5 鸟）与 `traits.diet`，产出只读 `WildlifeSpeciesCatalog`（species_id、学名、食性）；**不消费 occurrences 数值、不读 initial_state 的 NULL 值**。
- **数值来源**：世界目录下新增 `wildlife-params.yaml`（按 species_id 提供 D 级假设数值），逐项 `[调参]` 并由老板逐项拍板；Seed 物种与配置键必须一一对应，缺失/多余启动即报错。
- **与既有池**：鱼/猎物池在全部 profile 原样保留（过渡机制，ADR 010 §2.3）；E4 新种群只覆盖 Seed 5 鸟，**不合并物种类、不建立池↔种群映射**（映射与升级另立裁决）。
- **与 E3**：只经 `EnvironmentQuery` 只读斑块状态与邻接；取食经契约落到同一斑块；E3 采集压力接口由本契约承担（人侧采集仍走既有池路径，不在 E4 改动）。

## 6. 事件清单与观察 / 回放

| 事件 | 归属 | 载荷要点 | 频率 |
|---|---|---|---|
| `wildlife_population_initialized` | Wildlife | unit_id、patch、species、adults、juveniles、energy_ratio、activity_state | 每单元一次 |
| `wildlife_born` | Wildlife | patch、species、count、adults_after、juveniles_after、energy_after | 繁殖时 |
| `wildlife_died` | Wildlife | patch、species、count、cause（starvation/age/predation/migration_loss）、after | 死亡时 |
| `wildlife_fed` | Wildlife | patch、species、granted_kg、energy_before/after、limited（是否被余量夹取） | 每次摄食 |
| `vegetation_foraged` | **Environment** | patch、species、amount、stock_before/after、litter_after | 每次获批摄食 |
| `wildlife_predated` | Wildlife | patch、predator_species、prey_species、count、prey_after、predator_energy_after | 捕食时 |
| `wildlife_migrated` | Wildlife | species、direction（in/out）、count、season、patch=（范围外） | 迁入/迁出时 |
| `wildlife_activity_changed` | Wildlife | patch、species、from、to | 状态迁移时 |
| `wildlife_diffused` | Wildlife | source_patch、target_patch、species、count、target_after | 邻域扩散时 |

- **渲染**：`observability/render.py` elif 链各配 `_render_*`，缺字段降级（reason=`missing_wildlife_field`），永不抛出；`vegetation_foraged` 用同一 reason 或 `missing_vegetation_field`。
- **回放**：`domains/wildlife/projection.py` 增 `_on_wildlife_*`（有状态语义的全部）；`domains/environment/projection.py` 增 `_on_vegetation_foraged`；`pytest -k replay` 保持绿。
- **量级**：49 斑块 × 5 物种 ≈ 245 单元 × 720 tick，摄食/消耗事件与 E3 同数量级；若实测膨胀再议摘要节律（改口径须回本档）。

## 7. 数值口径（白名单键清单，首轮值随实现轮逐项 `[调参]`）

| 键组 | 内容 |
|---|---|
| 物种表 | species_id（对齐 Seed 5 鸟）、diet、intake_kg_per_day、juvenile_intake_ratio、energy_per_kg、basal_loss_per_day、maturity_ticks、starvation_ticks |
| 繁殖 | breeding_seasons、breeding_energy_threshold、min_adults、offspring_per_brood、density_birth_decay |
| 死亡 | mortality_rate_by_season、juvenile_mortality_multiplier |
| 栖息 | habitat_suitability（community_type → 0–1）、capacity_per_ha、forage_seed_share |
| 迁徙 | migration_calendar（species → 迁入/迁出季节）、migration_survival_ratio |
| 扩散/捕食 | diffusion_energy_threshold、diffusion_cap_ratio；predation 链接表（predator、prey、max_prey_per_tick、energy_per_prey） |
| 初值 | initial_density_per_ha、initial_energy_ratio（D 级假设，逐项拍板） |

- 无 `wildlife` 节或无 `ecology_seed` → 种群模块不注册（缺省能跑）；坏值（负值/未知 species/空物种表/日历越界/食性链接指向未建模物种）启动即报错。
- EX-0 铁律：不得用 occurrences 或 `initial_state.quantity_value`（全 NULL）推数值；D 级假设必须显式标注，不冒充实测。

## 8. 验收口径

- `.check/accept_e4_wildlife_population.py`（固定 seed 20261118，720 tick）：
  1. `agent_error == 0` 且 `module_error == 0`；
  2. 全部单元有初始化事件；`population`/`capacity` 非负；
  3. 观察期内出现出生、死亡、摄食与至少一次迁徙日历切换（若该种配置迁徙）；
  4. **数量守恒**逐单元：`初始 + Σborn − Σdied − Σpredated − Σ迁出 + Σ迁入 ± Σdiffused = 终局`；
  5. **能量边界**：每单元摄食量累计 = Environment 侧 `vegetation_foraged` 累计（配对相等），能量比 ∈ [0,1]；
  6. **环境守恒**：E3 等式加入 `−Σforaged` 后逐块成立、无负值；
  7. 同 seed 二次运行事件流一致；`rebuild_state` 后种群与植被状态与终局一致；
  8. full profile 基线不变（gate 10 既有断言）。
- 专项测试（机制层）：可行性、边界（承载封顶/饥饿死亡/零摄食）、坏配置启动报错、渲染降级、回放投影、契约单向流动（Environment 不写种群、Wildlife 不写斑块）、gate 16。

## 9. 待裁决汇总（建议）

| # | 事项 | 建议 |
|---|---|---|
| 1 | 表达粒度 | **A 聚合种群 + 两桶年龄结构**（不建逐个体；个体人生档案只属人文域）；B 逐个体代理（量级大，留后续） |
| 2 | 物种范围 | **A 仅 Seed 5 鸟（EX-2）**；鱼/猎物池原样并存；B 升级池为种群（本阶段不做） |
| 3 | 空间单元 | **A 植被斑块 × 物种**（复用 E3 承载/邻接），不建节点↔斑块几何 |
| 4 | 初始数值 | **A 结构来自 Seed + 数值白名单（D 级逐项拍板）**；B 纯配置（备选） |
| 5 | 摄食契约 | **A 新增 `ForageImpact`，Environment 结算 `vegetation_foraged`**；B 事件直写（否决） |
| 6 | 移动口径 | **A 邻域扩散 + 季节迁徙**；B 逐 tick 寻路（deferred） |
| 7 | 捕食范围 | **A 伯劳→雀类最小捕食**；昆虫链/多级食物网留 E5 |
| 8 | 死亡尸体 | **A E4 记为损耗边界**，尸体→凋落物 E5 接入 |
| 9 | 饮水 | **A 只读水位阈值**（不写水源库存，简化假设显式登记） |
| 10 | tick N / LOD | **720 tick**；三档同行为，coarse 降频 deferred |

## 10. 实现落点清单（获批后按此落码）

| 改动 | 文件 |
|---|---|
| 种群模块（机制） | `domains/wildlife/population.py`（新，获批后创建） |
| 状态字段 | `src/vale/domains/wildlife/state.py`（`populations` + `BirdPopulationState`） |
| 摄食契约与被吃结算 | `src/vale/contracts/impacts.py`（`ForageImpact`）+ `src/vale/domains/environment/vegetation.py`（`apply_forage`） |
| 查询 | `src/vale/contracts/queries.py`（`EnvironmentQuery` 增斑块只读查询；`WildlifeQuery` 扩种群视图） |
| Seed 目录转换 | `world/ecology_seed.py`（新，数据集成边界；复用 EX-0 校验） |
| profile | `src/vale/world/assembly.py`（`ecology_modules` 注册种群模块 + 目录装配） |
| 配置与 schema | 世界目录 `wildlife-params.yaml`（新） + `schema/wildlife_params.py`（新） |
| 渲染 / 回放 | `src/vale/observability/render.py`、`domains/wildlife/projection.py`、`domains/environment/projection.py` |
| 门禁 | `tests/test_p8_architecture_gates.py`（gate 16：Environment↔Wildlife 无跨域直写） |
| 专项测试 | `test_e4_wildlife_population.py`（新；可行性/边界/坏配置/渲染/回放/守恒/契约单向） |
| 文档回写 | wildlife/00-overview 能力状态、audits/ecology-foundation 状态所有权表、README、本档落地注记、TASKS 修订注记 |

## 11. 落地注记（E4 实现，2026-12-11）

**基线**：HEAD `0aa4c19`，工作分支 `ecology-foundation`；设计冻结于本档，§9 十项老板裁决全 A（2026-12-11）。

**实现补充事件**（§6 九类之外，回放一致性与能量精确重建所需，已在 `.ai/STATUS.md` 登记）：

- `wildlife_matured`：幼体成熟进度跨阈值时触发，载荷 `count`、`adults_after`、`juveniles_after`（并隐式重置 `age_progress=0`）。`age_progress` 是成熟进度中间量，其连续累积值不进事件流（与"事件流表达有意义变化"一致），离散效果（幼体→成体）由本事件精确表达；回放对 `age_progress` 只校验边界 [0,1)，不逐值断言。
- `wildlife_consumed`：每 tick 每存活单元基础能量消耗后触发，载荷 `energy_before`、`energy_after`、`water_stress`。`energy_ratio` 是繁殖/饥饿/扩散的决策核心量，须精确回放；本事件与 `wildlife_fed`（摄食后）、`wildlife_born`（繁殖扣能后）、`wildlife_predated`（捕食获能后）共同覆盖能量的每一次变化，使 `rebuild_state` 逐单元能量与终局一致（专项测试 `pytest.approx` 断言通过，容差 1e-6）。

**载荷与 §6 表格的偏差**（实现时为精确回放 / 定位细化，不改变语义）：

- `wildlife_died` 的 `cause` 实际取值为 `starvation` / `natural` / `migration`；被捕食死亡走 `wildlife_predated`，不计入 died（§6 表格列的 `predation`/`migration_loss` 为预拟，未采用）。
- `wildlife_predated` 增加 `predator_unit` / `prey_unit`（精确到种群单元）与 `predator_energy_after`；捕食者获能改为每次捕食即时结算（与原循环后一次性结算数值等价，因捕食者成幼数在捕食过程中不变）。
- `wildlife_fed` 载荷键为 `granted`（非 §6 的 `granted_kg`），带 `energy_after`；`vegetation_foraged` 带 `granted`、`stock_after`、`cover`。
- `wildlife_diffused` 带 `source_adults_after`、`target_adults_after`，便于回放重建源 / 目标成体数。

**待外置常量（待裁决）**：`domains/wildlife/population.py` 模块级常量 `_WATER_STRESS_THRESHOLD = 0.3`、`_WATER_STRESS_LOSS_MULT = 1.5`（水位低于阈值时能量消耗 ×1.5）。本档 §7 白名单未列此键，当前为临时值 `[调参]`，待老板裁决是否移入 `wildlife-params.yaml`（如移入需同步 schema、YAML、§7、测试）。

**验证**（命令与真实输出见 `.ai/STATUS.md`）：

- 专项测试 `tests/test_e4_wildlife_population.py` 17 passed；gate 16（`test_p8_architecture_gates.py`）通过。
- 验收 `.check/accept_e4_wildlife_population.py` seed 20261118 / 720 tick：9 项断言全成立——245 种群单元、5 鸟全覆盖、终局 7425 只（不爆增不灭绝）、捕食 952 / 迁徙 147 / 扩散 79 / 繁殖 1176 / 成熟 588 均发生、取食守恒（Σfed = Σforaged = 88526）、回放能量逐单元一致、同 seed 二次运行事件流一致。
- 全量并行 788 passed（基线 770 + 新增 18），零失败零跳过；viz 36 passed；`scripts/check_schemas.py`、`scripts/check_docs_config.py` 通过。
