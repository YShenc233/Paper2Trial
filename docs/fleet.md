# 新增一台机器后，什么时候要补实验？

[English](#english)　·　[两台机器的合成示例](../examples/fleet.json)　·　[单条训练队列](reserve.md)

假设两台机器同时工作，第一台最快还有 80 小时，第二台最快还有 70 小时。打算离开三天，应该先给第二台准备至少 2 小时的有用实验。若后续批次接不上，两台机器当前已经接收的任务最快都只够 10 小时。

```bash
paper2trial --lang zh fleet examples/fleet.json --replay --out reports/fleet
```

打开 `reports/fleet/fleet.html` 查每条队列，程序可读 `fleet.json`。这个命令在本地做核对，不连接服务器，也不会授权或启动训练。

| 问题 | 示例结果 | JSON 字段 |
| --- | --- | --- |
| 当前批次最早什么时候跑完 | 10 / 12 / 15 小时 | first_current_seconds |
| 后续顺利接上，哪台先跑完 | beta，70 / 80 / 90 小时 | first_pools、first_exhausted_seconds |
| 什么时候最后一台跑完 | 80 / 90 / 100 小时 | last_credited_seconds |
| 全部列出的任务何时完成 | 仅在所有池都能核实时给出，否则为 null | all_listed_seconds |
| 想让每台机器都够用三天，最短的队列差多久 | 快情形下缺 7,200 秒 | shortfall_seconds |

三列顺序均为快、常见、慢。对每种情形独立求最小值和最大值，保留并列。时长是墙上时钟经过的秒数。它们不表示卡时、概率区间或所有执行位一直忙。最后一组可能只占一张卡。发生阻塞时，末台时长只覆盖有证据的批次，无法给出所有计划的完工日期。

## 接入自己的调度器

顶层只放 `pools` 数组。每个资源池内的批次串行接续，池间可以并行。共用同一张卡交替跑的两条队列不符合假设。每池包含以下五项。

| 字段 | 从哪里来 |
| --- | --- |
| id | 稳定的池标识。用简短代号即可 |
| resources | 此池独占的一组设备代号。全局唯一。每张卡可以有多个执行位 |
| chain | 一个完整的 [reserve 输入](reserve.md)。各池共用同一个 goal_seconds。每个 stages 项的 groups 和 fits 指未结束组及其拟合预算，seconds 是已经扣除进度的剩余时长 |
| tickets | 从批次 id 到所有剩余任务组标识的映射，含在途和等待。每组只出现一次，已完成的批次传空数组 |
| oldest_heartbeat_seconds | 采集时最旧的在途工作心跳距当时多少秒。未知填 null。旧心跳加上采集后的时间不能超过 fresh_seconds |

从原始记录核对协议、心跳、所有权、前驱和接续凭证。跨机重复的同组必须有相同的标识。推荐按批次、固定协议摘要和该组原始编号计算稳定标识，**不要把机器名拼进去**。同样的编号可以在不同批次重新使用。合并前先排除重复写入的完成记录和同一任务的多份心跳。id 和代号使用 1 到 80 个 ASCII 字母、数字、点、下划线或短横线，至少一个字母或数字。程序不能识别被故意分配不同标识的同一个任务。

### 什么时候按零小时算

- 缺少或无法核实磁盘余量、没有活跃执行位、缺少工作心跳、采集过期或采集时间在未来，均不计该池的时长。两个池若用同一个磁盘，不能把两份可用容量相加。
- 磁盘仅达到续跑线时只计当前批。某个批次缺接续凭证、失败或前驱不符，从该处起的时长不计。查看 pools 中的 status、capacity 和 reasons。
- 资源或任务组重复、组数不一致、输入格式不合法时拒绝汇总。不能拿另一台机器的正常数据掩盖缺失报告。调用端仍需核对是否收齐预期的机器和批次。
- 清单里的组数只代表采集时有记录的工作。容量、心跳只影响时长。时间归零可能意味着需要重新采集。

真实运行时去掉 `--replay`。系统以当前 UTC 为准，各池只扣除一次采集以来的时间。历史复盘以最晚的采集时刻为共同起点，早采到的记录仍可能过期。重放时请核对日期，禁止拿旧记录推断今天的容量。

## English

Run `paper2trial fleet examples/fleet.json --replay --out reports/fleet`. Open the offline HTML or inspect the JSON. In the example the earliest pool runs out after 70 hours in the fast scenario. A 72-hour goal leaves a two-hour shortfall. The last credited pool ends after 80 hours. Without successors the earliest current stage lasts only 10 hours.

Each pool wraps a [serial reserve](reserve.md#english) in `chain`. Supply a unique pool id, disjoint physical `resources`, a list of remaining `tickets` keyed by each stage id and the age of the oldest running worker heartbeat at observation. Use stable task identifiers independent of the host and include in-flight work once. Pass the same time goal to every pool. Durations are wall seconds remaining after accounting for partial progress. The minimum measures when the first pool exhausts its credited work. The maximum describes the last credited pool. Neither measures utilization or guarantees uninterrupted work.

The live command uses UTC now. Replay aligns to the newest observation and ages all older ones. Missing or expired heartbeat, unchecked storage and no busy slots give zero time credit. Insufficient disk to launch the next stage limits credit to the active stage. A failed dependency excludes its suffix. Verify host coverage and inputs separately. No network, scheduler or agent actions are taken.
