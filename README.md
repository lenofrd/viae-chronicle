# Vale Chronicle

[人与社会并重的世界规划](decision/01-world-plan.md) · [实验与诊断](scripts/RESEARCH.md)

修仙界边缘凡人小镇 Brookvale 的文字人生模拟器。

世界按逻辑时间 Tick 自演化，NPC 自主生活、拉扯、成长；任何角色从出生到死亡的全部经历——流水账、关键转折、传记——都可随时查阅。

**这不是种田游戏，也不是挂机 RPG。** 核心产物是「可持续产出、因果可追溯的个体人生档案」。

## 设计哲学

**环境是主语，人是谓语。** 气候、灾害、制度逼迫人做选择，选择累积又改变环境；命运必须因果可循。

- 纯规则驱动，不接 LLM 实时推理；LLM 只做事后叙事渲染。
- 确定性、可重放、低算力，可快进跑几百年。
- 事件是真相，状态是投影；所有状态改变写入 SQLite 事件流。
- 机制与配置分离；业务数值在 YAML，schema 用 Pydantic。

## 仓库结构

```text
src/vale/    规则、世界组装、事件日志与观察层
config/      世界与共享参数
scripts/     研究入口、实验策略和检查工具
tests/       自动化验证
decision/    产品方向与决策
docs/        系统设计与协作历史
viz/         可选的本地观察界面
```

## 快速开始

在仓库根使用 Python 3.11+。安装和环境数据见[研究说明](scripts/RESEARCH.md)。

```bash
python -m pytest -q tests/test_research.py
python -m scripts.research --baseline-only
```

研究模拟使用内存库。查阅已有存档可用 `viz/app.py` 或[事件查看器](docs/design/systems/observability/01-event-viewer-cli.md)。持久化入口 `scripts/run_xigu.py` 可能覆盖 events.db。运行前请确认输出位置。

## 进展与历史

[协作进展](docs/collab/PROGRESS.md) · [2026-11-26 阶段记录](docs/collab/history-2026-11-26.md)

## 协作方式

本仓库面向多人协作，`main` 受保护，**所有改动走 Pull Request**。

- **有疑问、发现数据异常、想提需求**：在 GitHub 仓库开 **Issue**，写清涉及的分支/commit、事件样本、复现步骤。
- **想改代码或文档**：从 `main` 开分支 → 提 PR → 在网页上回复 Review 评论；不要直接 push `main`。
- **合并**：至少 1 人审核通过后由维护者合并；PR 作者不能自审。
- **讨论入口**：Issue / PR 评论 / Review；不另建本地问答文件。
- 不依赖未合入分支或未稳定事件；`conflict_*` / `debt_deferred` 等事件自任务 15 合入起可用；`acquaintance_changed` 自任务 16 起可用；`conflict_negotiation_round` 的 `social_adjustment` / `proposal_basis`（round=1）与 `initiator_name` / `responder_name`（round=1/2）自任务 17 起可用（只读元数据，旧库事件缺字段时渲染自动回退）；`impression_formed` / `impression_changed` 自任务 18 P1 起可用（依赖 PR #8 合入链）。

## 文档

- `docs/design/00-overview.md`：设计总索引。
- `docs/design/decisions/`：架构决策记录。
- `docs/design/systems/observability/`：事件查看器与字段字典。
- `docs/design/systems/society/agents/11-life-course.md`：生命历程与家庭模型。
- `docs/design/systems/society/agents/12-population-and-marriage.md`：婚配与生育模型。
- `docs/design/decisions/007-population-and-marriage.md`、`008-household-coordination-nutrition-and-voluntary-reserves.md`：婚育与家庭协作决策。
- `docs/design/locations/brookvale-town/`：溪谷镇剧本。
- `docs/design/locations/xigu-town-worldgen.md`：西谷镇世界生成。
- `docs/collab/PROGRESS.md`：面向协作者的已合入事实与 WIP 边界。

## 红线

1. 不接 LLM 实时推理。
2. 事件溯源：状态是投影，事件是真相；不改写旧事件。
3. 机制与配置分离，不硬编码业务数值。
4. 观察层只读：不写库、不建表；运行控制只控制模拟进程，不直接写状态。
5. 守恒与可追溯：资源与债务不得凭空产生或消失。
6. 不擅自修改已批准参数；改动单列「原值→新值→理由→影响」。
