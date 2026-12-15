# 溪谷镇研究入口

从仓库根运行。使用 Python 3.11+。完整模拟需另备 Xigu Environment Seed v2（manifest v3），设置 VALE_SEED_CACHE 指向包含 environment_seed_v2/seed_manifest_v3.json 及配套资产的目录。文件清单和 SHA-256 见 config/worlds/brookvale-town-001/world.yaml。缺少数据包时可运行单元测试或复核已有压缩包。新模拟只用内存 SQLite，输出目录必须尚不存在。离线复核仅依赖 Python 标准库。

```powershell
python -m pip install -e ".[dev]"
python -m scripts.check_seed
python -m scripts.research --seed 20261118 --output .check/run-a
python -m scripts.research --scenario plan --seed 20261121 --output .check/run-b
python -m scripts.research --read .check/run-b
python -m pytest -q tests/test_research.py
```

默认跑正式规则两个模拟年。plan 额外启用现有协作、预付、冬末签约与用水规划组合。两种场景分别在自身内部对照。增加 `--repeat` 可重复基线，要求全事件有序摘要（不含墙钟）和恢复检查一致。标准输出仅供分诊。report.json 保存个体证据、运行摘要、源码与配置指纹。压缩包仅保留四类事件及健康未满的恢复检查，不能替代完整世界存档。checks 各列依次为日、人员、阶段、恢复前健康、健康上限、饥饿、饥饿门槛、体力、体力上限、恢复体力门槛、恢复后健康。

## 验证边界

1. 枚举所有同日两人及以上的死亡，保留无解释事件。用 scan(run, 1) 检查单人遗漏。
2. 在未满健康、饥饿合格、体力上限无法越过严格门槛且按比例可恢复时，提出恢复受阻假设。逐次核对正值受寒损失、相邻健康值、无恢复、归零和失能时间。illness 是兜底分类。检查依据见 lifecycle.py 的 _apply_cold_exposure、_recover_health、_determine_death_cause 和 mortality.py 的 _process_death。
3. 用新世界、同种子和相同策略，仅给命中的人临时传入配置副本，将不可达门槛按体力上限折算。核对首个干预前的恢复输入。比较首次恢复、死亡日期和全村统计。群组干预可能改变他人行为。死亡延后、窗口结束未死亡、全村净变化分别计量。
4. 这是预设机制的自动检验。无法从未知机制中自由生成解释。未见死亡只覆盖观察窗口。跨版本、跨机器不能只凭种子认定同一世界。

## 干净副本复现基准

基于 1005461 的模拟规则，Python 3.14.2，720 日。上述命令生成的两组压缩证据均已离线复算，报告的 summary、clusters、outcomes 和 runs 一致。源码与配置指纹为 `6166ca8732b66f537b91f87b29e0d83b0225f9ef3d9b3e0a216331d94ba1cda7`，按文件字节计算，换行方式也会影响指纹。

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
