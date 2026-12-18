# 第二版执行与证据

依据 [世界规划第二版](01-world-plan.md)。用户已授权正式规则修改。基线是 6d5fdee 加工作区差异，原始代码在 .check/v2-original/source.zip 和 local.patch。恢复时解压到独立目录。旧研究脉络、失败目录与首次自动验收清单完整保留在 .check/v2-research-log-20261216.md。下文实验简称均相对 .check。无远端提交。

## 当前状态

2026-12-17。正式版 delivery/valley/world，重演 v2-valley-repeat，30 年多种子复查 v2-valley18。完整证据以 [验收](../delivery/验收.md)、[结局](../delivery/结局.md) 和 [复现](../delivery/复现.md) 为准。以下按先后保留研究过程，旧版结果属于对照。未经完整重跑不可覆盖任何目录。

## 十四项验收与证据位置

下列 v2-* 路径是本机实验编号。Git 仓库保留[结果说明](../delivery/验收.md)，原始数据库、证据包及本机实验目录需单独取得。

1. 空间与时间。多段路途预付返程、集市受闲时约束、日末小于 1 TU 计闲时不回体力。scripts.resource_audit 的 audit_routes 独立最短路、预算核验。v2-contracts、v2-slots.txt、v2-fractional.txt。
2. 自然独立。v2-offline-ecology 十年与 v2-coupled-empty 720 日无人对照。v2-feedback-all.json 旧密度试验第 504 日人类灭绝，河鱼恢复，继续模拟至 720 日。灭绝后全年测试见 v2-extinction-test.txt。
3. 生态扰动。v2-offline-ecology 正常/第二年春停雨 3600 天，2087199/2087110 次核对无差额。450 日土壤水 54.81/2.74 mm，生物量差 64820691 kg；720 日水量相等，生物量差 47220561 kg，3600 日仍差 459969 kg。根区水、繁殖批次、捕食相遇和生物量均为模型假设。
4. 库存与债。v2-control 重现 207 餐漏扣与 43 笔缺标签。v2-fixed 7572 餐实扣与应扣均 7000.68，原第 508 日借鱼结论失效。v2-allstocks 纠正柴薪舍入，v2-contracts 跟踪分户合同，v2-market-budget 隔离赶集，v2-standard-water 复查冬季死亡。最终逐户收支、合同、资源池须从完整世界 report.json 与 ledger.json.gz 核对。
5. 生理。v2-vitals720.txt 第 316 天回放误把债权家庭当人。修复后 v2-vitals720b.txt 248983 项通过。v2-symptom0/1/2 90 天 0/5/13 次短病，日风险 0/0.002/0.004，非实测。v2-care-evening、v2-care-two 仅为失能照护实验，不计入正式规则。scripts.life_audit 从首日快照串联健康变化。
6. 认知。v2-memory21、v2-memory18 用最近 16 次个人捕鱼、14 天半衰期。v2-fish-formal 第 8 日家庭误用个人记忆；隔离后 v2-normalized.txt 475389 事件相符。v2-clock-compare.txt 开关观察 480237 事件一致。v2-coupled-limit 4933–4937 卫宁获鱼不足，下一次务农，去记忆则捕鱼。信用撮合作为即时报价，名册公开范围与熟人限定需单列假设。
7. 家庭、社会。v2-coupled-index 和 v2-limited-index 核对成员、户主、婚姻。v2-world60 32 户解散写出 45 次，同日多名成员死亡导致重复结算。v2-double-before.txt 复现，v2-double-after.txt 26 项通过。closure.json 已确认去掉 13 条重复事件及相应的引用改号。
8. 双向反馈。v2-coupled-feedback.json 同天气、同开局。无人/原规则/5% 日限/361 日解除，期末鱼量 140/117.03/108.00/108.36，人口 0/22/21/20。解除前 266499 事件相同。旧零库存反转本轮 0 例。原规则与限额组 4826 周巧娘获 3.5/1.36，4924 下一人的捕获率 0.290/0.297。40 名初始居民中 7 人因两臂差异由死变生，6 人相反。比较不能归为某个单独行动的效果。
9. 跨代。v2-cohort18-index、v2-cohort21-index 为较早版 30 年队列，终局 9/27 人，镇内出生后成为父母 1/7 人。v2-parents18.json、v2-parents21.json 将亲代健康贡献关闭，保留新生下限；出生后间接分叉。v2-parent18 字段不同，配对改用归档源码的 v2-parent18b。
10. 敏感性。保留消亡样本，包括 v2-fish-encounter、v2-fish-18-encounter。v2-current18、v2-coupled-open 为两年基准，另测 v2-emergency18/21 与 v2-contact18/21。禁止以幸存数择参。
11. 重放。v2-world60-compare.txt 旧候选与重复运行 14381796 事件相同。v2-restart.txt、v2-restarted.txt 跨进程恢复至 720 日比对 481172 事件与状态。v2-branch-small2.txt 验证从只读原件复制前缀再续跑。正式版已另做 21600 日独立重演，见下方正式交付核对。
12. 性能。旧候选约 3775 秒、5.62 GB 数据库。正式版约 2578 秒，事件库 4525842432 字节。years.csv 的秒数与字节数是截至年末的累计值。
13. 回归。v2-final-tests.txt 核心 890 项通过，2 长程另测。v2-long-tests.txt 旧 40 年存活断言通过却被 strict xfail 标为失败，已删除过期标记并加模块错误断言，复核 v2-gate.txt。v2-viz-tests.txt 先前桌面测试。
14. 交付。delivery/inputs.zip 包含环境与生态两包的 20 个文件、版本和校验值；仅地形包导致 v2-frozen-ecology.txt 失败。正式版固定源码在 delivery/valley/world/source.zip，delivery/world 为早期共同权重对照。交付目录共 449 个文件通过清单校验。

## 2026-12-16 09:24 复核更新

- v2-final-tests 890 通过；v2-final-research 快验 35 通过；v2-final-two、v2-gate 各 1 通过，旧装配 14400 日终局 17 人；Tk 沙箱句柄失败，v2-final-viz-desktop 36 通过。v2-peak-year 360 日进程峰值 281759744 字节、123.38 秒，123294089 字节存储。
- v2-contact18/21 只允许家庭认识的联系人提供直接借粮，720 日新债基准 910/660 → 286/346，出生 14/15 → 9/16，终局 31/22 → 32/31。正式使用可达家庭的即时撮合，仅将报价家庭、地点和可借种类告知人物，撮合方用库存筛选。未模拟逐户问价的延迟。v2-emergency18/21 两年总餐次和人口均不变，18 第 181 日陈宁改先吃，21 摘要不变。
- v2-split-control 与 v2-split-quarter 使用 delivery/world 第 5400 日快照与 v2-world60 的同长前缀，正常分支至 6120 日逐条与状态相符。v2-split-effects.json 首次差异 3825077，林阿福新户分得鱼 27.67/13.84 份，粮债 84.85/42.42。第 5878 日林远取水/休息，第 5880 日林阿福休息/捕鱼，两组均 24 人。稍后用最终原档验证前缀。

## 2026-12-17 复核更新

- v2-build-final.txt、delivery/index/replay.json 和 audit.json 核验共同权重世界 21600 日共 14381783 事件。delivery/evidence/closure.json 确认仅删除 13 次空户重复解散，796 处引用随之改号。最早改号在第 11075 日，故分家及冬季分支的前缀不受影响。
- v2-winter25-control 从第 8640 日至第 9000 日的 243871 条新事件与状态相同。v2-winter25-emergency 将濒危进食排在冬季取水前，卫阿寿第 8967 日改为先吃，至第 9000 日健康 3.5，人口 23 → 24。原始摘录 delivery/evidence/winter.json。不能推出长期最优策略。
- v2-drive10、v2-drive20 在 60 天内分别切换 96、186 次，采用较小扰动，按种子与居民编号固定经济权重，旧配置默认关闭。v2-drive-formal 的 70255 条事件与 10% 原型一致。人物评分、时间反事实见 scripts.drive_audit。

## 2026-12-17 狩猎与分工反例

- delivery/individual/index 个人偏好世界 13171143 条逐条一致，续跑 360–720 日又核对 214221 条及终态。v2-drive-regression 891 通过。终局三兄妹，没有第三代。与共同权重版本均是已封存对照。
- 两个世界均未成功狩猎，查到生成镇错误沿用浅山草木池。v2-game-normal 改用兽径，仍无捕获，但第 511 条分工就分叉。v2-game-fast 单独将路程耗时降至四分之一，60 日 60 次捕获共 119.34 份。生成镇改用兽径，家庭先排除超时任务再分配，清除对应架构测试豁免。
- 修正版 delivery/valley/world 和 v2-valley-repeat，参数沿用个人偏好组。核验命令 python -m scripts.build_delivery delivery/valley/world .check/v2-valley-repeat delivery/valley/index delivery/inputs.zip。回归 v2-valley-regression。早期两组恢复分支用个人偏好组 source.zip 的旧脚本。修正版需另测断点、查询、证据包和清单。

## 正式交付核对

- v2-build-valley.txt 全部 13299236 条逐条一致，21600 日，104 人三代，第 10184 日灭镇。v2-valley29 和 v2-valley-half 两个断点续至第 10440 日状态与事件一致。v2-valley-quarter 改两次分家比例，首次差异 #5432598，终局余 11 人。原单次分家脚本拒绝两次分家，改用 v2-two-splits.py 逐次对账。v2-valley18-index 10800 日余 20 人。
- v2-valley-regression 首次失败两项，原预期允许超时任务占位、狩猎扣草木。新测试要求两名工人均能分到可行任务，兽径扣减且草木不变。v2-valley-regression2 891 项通过。证据在 delivery/evidence/valley.zip。
- 无需补跑封存结果。接手先运行 python delivery/verify.py。未来可做有容量的储水和损耗对照，查明水储量异常与饥饿集中度的联系，未纳入首版。保留原始失败样本，按验证需求生成新目录。

- 修正版 v2-valley-long 2 项、v2-valley-viz 36 项通过，日志见 delivery/evidence/tools.zip。

## 架构回归

- 第一版只读。旧 control 账本用当前 reconcile 复现 207 餐漏扣和 43 次缺标签。第 106 天混合库存、空户重复解散、错误猎物池、观察器写入已有目录和同长度串档已有自动反例，见 tests/test_evidence_contracts.py。
- .check/structure-reference.json 与 structure-equivalent.json 分别核对中间版和进食重构后的版本。相对 delivery/valley/world 均为 21600 日、13299236 条事件、61 对世界和运行时快照一致。structure-final-checkpoint/branch.json 复现第 2 至 360 日 272355 条事件和终态。structure-index 重建与旧版 13 个文件同哈希，replay.json 增加来源信息。structure-current、structure-current-long、structure-focus 测试日志分别 911、2、69 项通过，焦点测试含重叠项，覆盖新增的 21 项证据契约测试。
- 后续纯架构改动使用 scripts.regression，命令见 scripts/RESEARCH.md。变更模拟假设另做单因素实验。首版缺配置指纹，核对范围按结果中的 runs、paired_snapshots 判断。未改写本轮的历史结论。
