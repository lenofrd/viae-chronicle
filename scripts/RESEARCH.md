# 溪谷镇研究入口

准备好下述环境后，从仓库根运行 `python -m scripts.research`。默认在 `.check/research/` 下自动新建独立目录，路径写入 stderr，stdout 只输出 JSON 摘要。指定 `--output` 可自行命名。这里的 `report.json` 属于 research 诊断结果。联合模拟即使审计失败也可能留有同名文件，须检查退出码与完成凭证。

用 `python -m scripts.research --list` 列出默认目录下有基线的实验。用 `python -m scripts.research --read 新目录 --against 旧目录` 离线验证重构，比较种子、场景、天数、事件摘要、恢复检查、统计、诊断与资源审计，忽略耗时。差异返回非零。两个目录需包含相同种类的实验。

使用 Python 3.11+。完整世界需要 Xigu Environment Seed v2（manifest v3）和 Ecology Seed v1 两套数据。将 VALE_SEED_CACHE 指向同时包含 environment_seed_v2 和 ecology_seed_v1 的父目录。文件清单和 SHA-256 见 config/worlds/brookvale-town-001/world.yaml。研究命令 research 使用内存 SQLite，joint_audit 则以磁盘 SQLite 保留完整事件。两者都需要新的输出目录。

## 先选运行入口

| 目标 | 入口与差异 |
|---|---|
| 重现首版正式历史 | 按[冻结版步骤](../delivery/复现.md)解压源码和输入包。使用 `--valley` 查档。Git 克隆不含大文件。 |
| 验证当前引擎 | `scripts.joint_audit` 将配置传给 `full_modules`，正式世界有植被和动物种群。看 `report.json` 的 `modules` 确认实际装配。 |
| 快速诊断死亡和策略 | `scripts.research` 经 `research_trace` 调用 `food_experiment.simulate`。该路径调用 `full_modules(seed)`，省略依赖配置的植被和动物种群。不可用它验证完整自然史。 |
| 无人世界 | 在脚本中调用 `scripts.joint_audit.run(Path(...), seed, days, uninhabited=True)`，从 `pathlib` 导入 `Path`。此参数仅在 Python API 提供。 |
| 本地可视化 | `viz_modules` 只装配气候、生态和居民。查看正式历史请读取已封存的表格与索引。 |

在仓库根安装开发依赖。PowerShell 示例假定已设置 `VALE_SEED_CACHE`。若有完整交付包，也可先把 `delivery/inputs.zip` 解压到一个空目录，并将环境变量指向解压根目录。

```powershell
python -m pip install -e ".[dev]"
python -m scripts.check_seed --seed all
```

不带 `--seed all` 时只检查环境数据。此处的 seed 是外部数据包种类，模拟命令的 seed 才是随机种子。

## 第二版联合模拟

先核对 [执行记录](../decision/02-progress.md)。正式复现使用交付包中的源码与数据，普通实验在仓库根运行。模拟完成后再打开数据库，避免只读长事务阻塞写入。观察年度进度可读 checkpoints.jsonl。历史支线以新库接续，不覆盖原库。

```powershell
$env:PYTHONPATH="src"
$env:PYTHONUTF8="1"
python -m scripts.joint_audit .check/town-example --seed 20261121 --days 720 --drive-spread 0.1 --snapshots --memory-days 14
python -m scripts.history_index .check/town-example .check/town-example-index
python -m scripts.branch_history .check/town-example .check/town-branch 360 720
```

`--drive-spread 0.1` 设置个人生产偏好，省略时沿用配置。`--memory-days` 仅校验并记录当前捕鱼经验参数。误用不同值会报错。snapshot_errors、errors、nature.errors、human.issues、pools.errors 中任何一项非空都应保留现场并排查。分支工具仅适用于含 runtime 文件的完整世界。

## 轻量诊断与策略实验

```powershell
python -m scripts.research --seed 20261118 --output .check/run-a
python -m scripts.research --scenario plan --seed 20261121 --output .check/run-b
python -m scripts.research --read .check/run-b
python -m pytest -q tests/test_research.py
```

`--scenario` 默认 `standard`，用诊断入口运行两个模拟年。默认先诊断，再对符合条件的候选人运行隔离对照。

- 快速筛查用 `--baseline-only`，只跑一次，保留证据。摘要中的 `unexplained_in_clusters` 按日期和原始死因标签统计集中死亡中缺少完整受寒与恢复受阻证据的人数。它是待查线索，不直接判定规则有误。
- 需要专项明细时用 `python -m scripts.research --scenario plan --details`。只打印该策略的原始统计，不写证据或做对照。原六个实验模块只提供策略与模拟函数，命令统一使用本入口。

| 实验 | 场景 |
|---|---|
| 食物共享 | food-share |
| 劳动 | labor-stay、labor-reap、labor-cooperate |
| 迁居 | move-stay、move-one、move-all |
| 工资 | wage-share、wage-daily、wage-advance |
| 冬季签约 | winter-base、winter-early |
| 用水 | water-base、water-fixed、plan |

plan 额外启用现有协作、预付、冬末签约与用水规划组合。每个场景在自身内部对照。增加 `--repeat` 可重复基线，要求全事件有序摘要（不含墙钟）和恢复检查一致。标准输出仅供分诊。report.json 保存个体证据、运行摘要、源码与配置指纹。压缩包保留死亡与健康事件、行动摘要、供给与恢复检查。审计包另存逐日库存和核账所需交易，省略不参与收支的重复动作，但保留总计。两者都不能替代完整存档。checks 各列依次为日、人员、阶段、恢复前健康、健康上限、饥饿、饥饿门槛、体力、体力上限、恢复体力门槛、恢复后健康。

## 资源守恒

`python -m scripts.research --scenario plan --seed 20261121 --audit-resources` 独立跑基线。用 `--read` 从同目录的 base.json.gz 和 ledger.json.gz 复算。report.json 的 audit 保存异常明细，账本单位为百分之一，摘要 food_shortfall 为原单位。

逐日核对全部家庭库存。计入登记、采集、收获、取水、日耗、烹饪和归公。按实际进食扣减重建库存，另按年龄和库存上限核验应扣量。检查取水入户、交易、婚资、分家及新增借贷的双边变化。债务按物资核对新增、归还、催收、豁免和核销。缺失物资标签时只展示每日余额差额能否对上，不推定单笔类型。

范围限于家庭账，未追踪归公后的公共资产。日净额无法排除日内相互抵消的错误，缺少事件的外部来源会显示为待查差额。

## 资源调查

`python -m scripts.research --scenario plan --seed 20261121 --investigate` 从新基线生成独立实验，不叠加恢复干预。用 `--read` 复核同目录的压缩记录。旧记录若缺动作数据，只输出原诊断。

默认回看失能前 30 天，按同日多人死亡筛查。记录个人和末次所属家庭的行动、借入及动作带来的食物增量。家庭窗口可能包含成员迁入之前的活动。饥饿超过伤害线时有过零库存动作即入组。按人统计，家庭借入不可跨人加总。进食后饥饿下降而总库存未减单独列为记账异常。

- supply 从首个暴露日起，为入组家庭在日初断粮时按每名成员一份成人餐补粮。share 独立测试全村存量转移，沿用原互济策略，仅在暴露日有家庭超过 45 天储备时提出。两组干预范围不同，不能直接排名。
- travel 对失能前一天成功借食、最后仍饥饿且有食有水却休息的人，仅免去该日进食往返时间。保留体力成本。
- 比较干预日前全事件摘要与当日初始库存统计。报告断粮高饥饿天数降低且有进食、死亡未提前的人数，出行组报告当日进食人数。另列末日有行动者和全村存活人数变化。群体影响可能外溢，单个种子无法证明普遍规律。无证据的死亡保持待查，真实灾荒是否符合设计需要另行判断。

## 验证边界

0. `unreachable_recovery` 按阶段、体力上限与门槛汇总实际遇到的恢复阻塞，列出最早日期与去重人数。只需健康未满、饥饿合格、体力上限不高于严格门槛且健康未变。未发生死亡也会报告，人数不等于死亡人数。预警在模拟或离线复核结束时输出。
1. 枚举所有同日两人及以上的死亡，保留无解释事件。用 scan(run, 1) 检查单人遗漏。
2. 在未满健康、饥饿合格、体力上限无法越过严格门槛且按比例可恢复时，提出恢复受阻假设。逐次核对正值受寒损失、相邻健康值、无恢复、归零和失能时间。illness 是兜底分类。检查依据见 lifecycle.py 的 _apply_cold_exposure、_recover_health、_determine_death_cause 和 mortality.py 的 _process_death。
3. 用新世界、同种子和相同策略，仅给命中的人临时传入配置副本，将不可达门槛按体力上限折算。核对首个干预前的恢复输入。比较首次恢复、死亡日期和全村统计。群组干预可能改变他人行为。死亡延后、窗口结束未死亡、全村净变化分别计量。
4. 这是预设机制的自动检验。无法从未知机制中自由生成解释。未见死亡只覆盖观察窗口。跨版本、跨机器不能只凭种子认定同一世界。

## 历史基准 · 仅适用于旧版本

基于 1005461 的模拟规则，Python 3.14.2，720 日。当时生成的两组压缩证据均已离线复算，报告的 summary、clusters、outcomes 和 runs 一致。源码与配置指纹为 `6166ca8732b66f537b91f87b29e0d83b0225f9ef3d9b3e0a216331d94ba1cda7`，按文件字节计算，换行方式也会影响指纹。

|场景与种子|第 687 天死亡人数变化|候选中恢复且期末未见死亡|全村期末存活变化|
|---|---:|---:|---:|
|standard 20261118|4 → 0|4/4|17 → 21|
|plan 20261121|8 → 0|8/11|25 → 33|

两组都只有第 687 天出现连续受寒归零且恢复门槛不可达的多人死亡。幼年体力上限 40，恢复要求超过 50。试验仅在内存中将这些不可达门槛折算为 20。扩大到所有门槛受阻候选时，plan 另有 3 人至期末仍未满足恢复且无死亡的联合条件。数字是观测值，不能作为扫描输入或产品目标。

## 复用边界

- 新实验复用 food_experiment.simulate 的内存世界。保留 EventLog 和 review_world 的只读汇总。原始日志缺少恢复失败记录，故在研究实例上补充探针。run_xigu 会覆盖持久化 events.db，不用于研究。
- plan 依赖多层实验策略和实例方法替换。已检查协作与用水模式，未覆盖所有潜在交互。winter_water_probe 会修改嵌套配置，仅限新建世界。
- 早期工作区还含未提交的 debt.py 和 labor.py 调整。相同 standard 种子当时第 687 天有 2 人死亡，干净副本有 4 人。两次代码不同，不能据此把差异归因给其中一个模块。
- 旧探针预读名单，改用全村事件扫描。原始存档、压缩证据和可再生报告不入库。调整诊断逻辑后优先用 --read 复核，调整规则或策略后重新模拟。


## 本机历史资料

2026-12-15 清理前的六份 1214 实验库和两份临时检出目录已完整打包到 `.check/archive/research-20261215.zip`。路径相对 `.check/`。查阅本机旧报告引用的数据库时，按需解压到独立目录，将查询路径指向副本。归档不随 Git 分发。

## 大型事件库的读取

优先用 `python delivery/read.py --valley --event 6704263` 定位单条记录。冻结的旧 CLI 在过滤前读取全表，不能靠 `--limit` 限制其内存。当前版本使用只读游标。查大库先指定事件号或日期，人物筛选可能扫描多行。整库导出仍需要足够的磁盘空间。不要在正在写入的长程库上开启长读事务。

## 第二版正式存档

在仓库根运行 python delivery/verify.py 检查已封存档案。正式版查询使用 python delivery/read.py --valley --year 28。独立重演、分支、外部输入与三组版本的对应关系见 [离线复核](../delivery/复现.md)。研究输出使用新目录，原始版本留在各自的 world/source.zip。
## 跨版本行为回归

在仓库根配置好外部输入后，使用一个尚不存在的输出目录。

```powershell
python -m scripts.joint_audit .check/candidate --seed 20261121 --days 21600 --drive-spread 0.1 --snapshots --memory-days 14
python -m scripts.regression delivery/valley/world .check/candidate
python -m pytest -q tests/test_evidence_contracts.py
```

joint_audit 的新运行用 complete.json 校验输入、报告与资源账。report.json 也可能保留失败记录。regression 比对全长事件、逐日状态和共同快照，paired_snapshots 为 0 表示未做状态快照比较。首次交付没有有效配置指纹，该列显示 null。build_delivery 另要求两次运行源码一致。历史分支优先使用原封存源码，新格式分支会核对原配置、引擎、快照、随机状态文件和已复制事件前缀。未封存的旧实验可用原版本复核。
