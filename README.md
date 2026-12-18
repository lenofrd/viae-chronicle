# Vale Chronicle · 溪谷镇

一个由规则驱动的山谷模拟器。气候、水、植被和动物种群独立演化。居民在有限的时间和信息下劳动、组建家庭、借贷和分家。AI 用于研究和事后叙述，模拟过程中不调用语言模型。

[读六十年镇史](delivery/结局.md) · [看对照实验](delivery/对照.md) · [查验收证据](delivery/验收.md) · [运行与复核](scripts/RESEARCH.md) · [设计索引](docs/design/00-overview.md)

## 第一版跑出了什么

正式世界以 40 人开局。种子 `20261121` 的 21,600 天里共有三代、104 名居民。最后一户在第 10,184 天解散，之后山谷又运行了 11,416 天。另一种子 `20261118` 在第 30 年末仍有 20 人。这些是特定规则下的模拟结果，不能用于估计真实人口消亡率。

首版做过 60 年整段重演，覆盖 13,299,236 条事件和 61 个存档时点。当前范围是一个小镇与相连自然区域。百年性能、跨聚落迁移和常驻托管尚未验证。储水容量、食物保存和即时信用撮合仍是重要简化。

## 按手头的文件选择入口

| 你有什么 | 可以做什么 |
|---|---|
| 只有 Git 仓库 | 阅读四份交付说明、检查源码和测试。交付文中的数据库与表格链接需要本地完整包。 |
| 另有环境和生态种子包 | 生成新世界、做无人对照或研究策略。只设置随机种子无法替代外部数据。 |
| 另有完整 `delivery/` | 校验封存文件、查询人物和事件、用冻结源码复现。正式世界在 `valley/`，根目录及 `individual/` 是两个早期对照。 |

### 验证开发环境

仓库根目录，Python 3.11 或更高。首版封存环境是 Windows、Python 3.14.2。

```powershell
python -m pip install -e ".[dev]"
python scripts/check_docs_config.py
python -m pytest -q tests/test_evidence_contracts.py
```

### 生成一个短期世界

先将 `VALE_SEED_CACHE` 指向同时包含 `environment_seed_v2/` 和 `ecology_seed_v1/` 的目录。以下命令要求输出目录尚不存在。示例取正式世界的种子和生产偏好参数，只运行前七天。

```powershell
python -m scripts.check_seed --seed all
python -m scripts.joint_audit .check/town-seven --seed 20261121 --days 7 --drive-spread 0.1 --snapshots --memory-days 14
```

运行后检查 `complete.json` 和 `report.json`。已有同名输出时换新目录。研究策略、断点与跨版本比较见[研究说明](scripts/RESEARCH.md)。

### 直接查封存历史

只需 Python 标准库和完整交付包。第 10,135 天杨阿寿借出五份鱼，可沿最后一条命令看到两户借贷前后的库存。

```powershell
python delivery/verify.py
python delivery/read.py --valley --year 28
python delivery/read.py --valley --person child_25
python delivery/read.py --valley --event 6704263
```

大型事件库优先用上述索引查询。旧快照里的 `vale.cli events list` 会先加载整库，即使 `--limit 1` 也可能耗尽系统内存。当前工作区的流式读取修复不改变旧源码压缩包。

省略 `--valley` 会查询共同权重对照。同一编号在不同世界可能指不同的人。重演与恢复步骤见[封存版复现说明](delivery/复现.md)。

## 仓库结构

```text
src/vale/    模拟引擎、领域规则、契约与观察层
config/      世界配置、外部数据契约和共享参数
scripts/     研究、审计、索引、续跑和回归
tests/       行为与架构测试
decision/    世界规划、当前进展和证据索引
docs/        设计、架构决策与协作历史
delivery/    交付说明、查询和校验工具；大型档案另存
viz/         可选的本地 Tk 界面和测试
```

## 协作与变更

以[世界规划第二版](decision/01-world-plan.md)和[执行记录](decision/02-progress.md)为起点。通过 Issue 记录问题、种子、版本、事件号与复现步骤。向 `main` 合并走 Pull Request，由其他维护者审核。分支状态见[协作说明](docs/collab/PROGRESS.md)。

- 观察工具只读。`python -m vale.cli run` 会重建自己的 `cli_run.db`。查询已有库请用[事件查看器](docs/design/systems/observability/01-event-viewer-cli.md)。
- 保留原始历史、失败样本和配置。规则调整记录原值、新值、依据和影响，单独做配对实验。
- 纯重构要核对事件、收支和状态。完整续跑还需要随机数与模块内部累积量，单独一个 SQLite 文件不足以保证未来一致。
