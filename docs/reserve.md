# 卡上还有多少可以独立运行的实验？

[多机汇总](fleet.md) · [队列与额度](queue.md) · [任务票](tickets.md) · [可运行示例](../examples/reserve.json) · [English](#english)

例如，当前批次还剩 6 次拟合，下一批 4 次需要前一批成功才能开始。若后台排队凭证失效，研究者需要知道还有 6 次可以继续跑，以及哪 4 次需要复核。把两批都算作运行中会推迟准备下一轮的时间。

```bash
paper2trial --lang zh reserve examples/reserve.json --replay --out reports/reserve
```

打开 `reports/reserve/reserve.html` 查看按批次展开的核验表。命令行只打印接手所需的数量、时长、排除原因和指纹。`reserve.json` 另含逐批明细。示例为合成数据。回看模式把时钟停在观测时刻，永远不能据此启动训练或消耗新的 AI 额度。

| 合成示例 | 剩余调度组 | 剩余拟合 | 快 / 中 / 慢三种估计（秒） |
|---|---:|---:|---:|
| 已接收的当前批 | 3 | 6 | 300000 / 320000 / 340000 |
| 需前批成功的下一批 | 2 | 4 | 100000 / 120000 / 140000 |
| 前提全部成立时 | 5 | 10 | 400000 / 440000 / 480000 |

示例的目标是 500000 秒。快情形仍缺 100000 秒。把最后一项的 `lease` 改为 `false`，当前 6 次保留，后续 4 次全部排除，缺口变成 200000 秒。**连续三天用 259200 秒**。即使快情形达到目标，也需要分开看当前批、依赖后续成功的部分以及最先空闲的位置。单机停机、排队失败、空闲位置和早停都会影响实际吞吐。

## 磁盘空间不够时，三天的任务能跑多久？

有些调度器允许在当前批次继续派活，启动下一批时则要求更多空间。把下面的 `storage` 放进示例的顶层对象，和 `stages` 同级。三个数字以字节为单位，分别等于 9、8 和 10 GiB。

```json
{"storage": {"free_bytes": 9663676416, "continue_bytes": 8589934592, "start_bytes": 10737418240}}
```

队列仍有 10 次拟合。快情形的清单合计 400000 秒，按观测时容量只计当前批的 300000 秒。读取 `storage.credited_seconds` 和 `storage.shortfall_seconds`，后者为 200000 秒。顶层时长与缺口继续描述原清单。等待空间恢复的时长未知，此时应暂缓推算完成日期。

| 观测情形 | 状态 | 容量约束下计入的工作 |
|---|---|---|
| 可用字节达到启动线 | `clear` | 有证据的当前批和后续批 |
| 达到续跑线，低于启动线 | `limited` | 有证据的当前批 |
| 低于续跑线 | `paused` | 后续调度记零。已启动作业可能继续 |
| 读不到容量，或观测无效 | `unknown`、`stale`、`future` | 保守记零。两项容量判定均为 `null` |

在采集队列时同时检查实际写入的磁盘。只合并适用同一对阈值的阶段。空间恢复后还要复查排队凭证。`can_continue` 和 `can_start` 只说明容量是否达标。内存、排队顺序、运行许可和 AI 用量需另行核对。历史回看仅反映当时状态。

## 从训练系统生成可信输入

1. 每份输入只放共享同一组执行位、按前驱顺序串行交接的批次。不同机器或并行资源池分别计算。用 [queue](queue.md) 另算已接收任务何时有执行位空闲。执行位的数量也和 Agent 并发上限分别计算。
2. 在训练系统里核对批次清单和前驱指纹、回执、资源占用、后台进程及真实排队顺序。检查是否暂停或已有失败记录。只有确实保有排队资格的批次才传 `lease=true`。快照内的布尔值是调用者提供的证据，工具无法代查另一台机器。
3. 调度器可以把多个独立训练打包成一组。同一个模型的重放评估、多个时间切片和多项指标都不增加 `fits`。估算每批的剩余墙钟时间时已经考虑组内并发，合计串行批次时不再除以执行位数量。使用相同模型、数据规模和资源共享方式的近期耗时。
4. 真实核验使用新采集的快照，去掉 `--replay`。从第一个缺失前驱、失去租约、阶段错误或失败的批次起，整段后续工作进入 `blocked`。即使某个失败批次没有剩余拟合，它仍阻止后续阶段通过。过期和来自未来的快照全部排除。格式有误则在写报告前退出。
5. 给 AI 先读 `accepted_fits`、`conditional_fits`、`blocked`、`reserve_seconds`、`shortfall_seconds`。出现缺口或失败时再读对应阶段、回执和日志。检查实际训练进度时不必装载权重和测试分数。下一批研究应当有明确问题、对照和停止条件。

## 字段与界限

输入只接受下列字段。数字均为整数，布尔值不能代替数字。

| 顶层字段 | 含义 |
|---|---|
| `observed` | 观测时间，UTC，精确到秒，形如 `2030-01-02T03:04:05Z` |
| `fresh_seconds`、`goal_seconds` | 快照有效期 1–86400 秒，储备目标 1–31536000 秒 |
| `workers` | 1–1024 个训练位置 |
| `anchor` | 本段之前已经确认完成的批次的 SHA-256，首批从零开始时填 `null` |
| `stages` | 1–1024 个阶段，按实际接续顺序给出 |
| `storage`（可选） | 只含 `free_bytes`、`continue_bytes`、`start_bytes`。三者均为 0 至 2⁶³−1 字节的整数，可用量读不到填 `null`。续跑线不得高于启动线。省略整个字段时沿用旧输出，不评估容量 |

| 每阶段字段 | 含义 |
|---|---|
| `id` | 1–80 个 ASCII 字母、数字、点、横线或下划线，至少一个字母或数字 |
| `protocol`、`previous` | 本阶段和前一阶段的完整 SHA-256，各 64 个小写十六进制字符。第一项的前驱需等于 `anchor`。ID 和指纹各自唯一，不能重复锚点 |
| `state` | 已完成 `complete`、当前 `running`、有前提的 `waiting` 或失败 `failed` |
| `lease` | 经调用者核实仍有效的后台资格，布尔值 |
| `workers_busy` | 占用位置，0 到 `workers`。等待和完成态必须为 0 |
| `groups`、`fits` | 剩余调度组和拟合数。正常未完阶段均为正，满足 `workers_busy ≤ groups ≤ fits ≤ 10⁹` |
| `seconds` | 快、中、慢三项非降的剩余秒数。正常未完阶段均为 1–31536000。已完成时位置、计数和时间均为 0。失败时可全零，或保留剩余数量并给出三项合法估计或全零 |

合计时将快照年龄向上取整到秒，先把各批相加再扣一次年龄，各值最低为零。时间经过不改写观测到的拟合数量。年龄超过有效期即排除，等于有效期仍有效。训练储备与 AI 用量分别管理，继续工作前必须按 [团队协议](team.md) 重新取得真实用量和授权。

## English

Optional `storage` records the free space and two dispatch thresholds in bytes at observation time. In the example above, 9 GiB free covers the 8 GiB threshold for the current stage. The next stage needs 10 GiB. The inventory retains all ten fits. Only six accepted fits count toward `storage.credited_seconds`. Use `storage.shortfall_seconds` for the adjusted gap. A missing reading (`free_bytes: null`), an old or future observation, or a pause credits zero. Jobs in flight may still finish. No estimate covers the wait for space. Recheck evidence and permissions before scheduling.

Run `paper2trial reserve examples/reserve.json --replay --out reports/reserve` for an offline audit. Use one snapshot per serial pool. Supply a completed prefix, one current stage if work is active, then waiting stages. Verify process identity, lease order and predecessor receipts at the source. Each stage reports the number of scheduling groups, unique remaining fits and three estimates of wall time after internal concurrency.

The CLI returns a compact summary. Open `reserve.html` or read `reserve.json` for the full evidence. A failed stage, a missing lease or a broken predecessor excludes that stage and every successor. Stale and future snapshots receive zero credit. The tool applies elapsed time once to each cumulative scenario. The fast scenario sets the planning shortfall. For live input remove `--replay` and supply a fresh UTC observation. The command is read-only with respect to the trainer and grants no spending or launch authority. Use [queue](queue.md) alongside this report to check quota and the first free slot.
