# 给谁更多训练时间

[English instructions](#audit-a-continuation-rule) · [实验记录](experiments.md) · [返回首页](../README.md)

假设只有两个名额。方法甲整体误差小，方法乙在稀有事件上误差小。保存两者后，在后期按整体误差选择甲。报告甲的整体误差和乙的事件误差，会把两个模型看成一个能力更强的模型。这里将这笔代价单独列出。

## 使用顺序

1. 在实验开始前固定候选、数据、预算、主指标、辅助指标和对照。用同一个训练前缀准备两个 [Plan](experiments.md)。两段均限单种子 VALID。后期先准备 `plan.json`。
2. 运行短训。每项输出完整 `records.jsonl` 后，用 `shortlist` 读取短训目录与长训计划文件。它不读取长训分数。复制终端给出的 `pin`，连同协议保存在独立记录里。
3. 做策略验证时，所有方法都要跑到长训终点，包括被淘汰的方法。用 `replay` 核对两边并查看 `replay.html` 或 `replay.json`。保留原始失败记录，有缺项时不生成成绩。

用下面的内容创建 `rule.json`。主指标直接沿用计划。方向可以是最大化或最小化。

```json
{
  "secondary": "active_mae",
  "size": 2,
  "period": "later",
  "proxy": "rmse",
  "fixed": ["prior", "flat"]
}
```

```sh
paper2trial --lang zh shortlist rule.json short long/plan.json --out locked
paper2trial --lang zh replay locked/shortlist.json short long --pin PIN_FROM_FIRST_COMMAND --out results
```

两份计划的 `budget.epochs` 须为递增正整数。要复用同一评分集，选择 `fixed` 时段，保持 `valid_id` 及可选的 `budget.valid_percent` 一致。选择 `later` 时段，两边都要提供按时间排序、互不重叠的百分比左闭右开区间，且 `valid_id` 要改变。可以改变提问文字和快照 `budget.pin`。其他计划字段必须一致。`proxy` 和 `fixed` 对照组可以省略。

正常记录还需要下列四个由训练器计算的 SHA-256 字符串，使用 64 位小写十六进制。按稳定的张量名称、形状、类型和连续字节计算模型摘要。避免把序列化时间或机器路径混入。模型不必存盘。

| 字段 | 计量对象 |
|---|---|
| `initial_digest` | 拟合前参数 |
| `epoch_order_hash` | 短训截止时的有序样本轨迹，长训也只记此前缀 |
| `prefix_digest` | 恰到短训轮数时的参数 |
| `model_digest` | 本次预算终点的参数，短训应与 `prefix_digest` 相同 |

原样保留两份记录。请勿手工补写未知摘要。需复用相同样本、变换、标签和训练起点。若学习率计划依赖总轮数，短训通常不能当作长训前缀。此时单独研究预算改变的效果。

## 读表

设 S 是保留集合，j 是在 S 中根据长训主指标挑出的一个模型。下面用越小越好的辅助指标 A 说明。

- 集合辅助代价等于 S 中最小的 A 减全体最小的 A。
- 定夺代价等于 A(j) 减 S 中最小的 A。
- 单模型辅助代价等于两者之和。主指标与其余列都可以从 `chosen_values` 还原到同一模型。

报告自动保留全体并列赢家，选择单个模型时按计划顺序破同分。`reserve` 在主指标前 k 名里留出一个名额给辅助最优者。若已入选，名单保持不变。`proxy` 和 `split` 分别表示按代理指标排序、只保留一个代理名额。固定组按同样名额计算。随机对照给出均匀无放回的精确期望。

只有在平均主指标代价严格降低、命中数不降、两项辅助代价均不升、胜过空模型的次数满足计划且不低于原规则时，才提示换新数据复核。两项指集合与单模型代价。这个判断只针对候选保留规则。某个模型是否能晋级，仍看原实验检查。摘要不保证数据无泄漏，也不能证明登记时间。

## Audit a continuation rule

Use the two commands above on single-seed VALID records. Fix a short and longer plan before any scores are visible. Save the first command's pin separately before observing later outcomes. The second command requires every method, including eliminated ones. Retrospective replay is useful for debugging and cannot serve as evidence of prior registration.

Increase `budget.epochs`. Use `period="fixed"` for identical validation IDs and ranges, or `period="later"` for different IDs and disjoint ordered `budget.valid_percent` ranges. The question and budget snapshot pin may change. Keep all other plan fields fixed. The secondary metric must be distinct from the primary. Both the proxy metric and a fixed list of exactly k controls are optional.

Each successful record supplies lowercase SHA-256 digests of initial model state, ordered sample IDs up to the early horizon, parameters at that horizon, and final state, using the four keys in the table. Use a stable serialization, and retain the original record order. These digests check declared evidence only. Verify the data loader and chronology independently.

With k places among n methods, compare the top k by primary score with replacing the last one by the secondary leader if missing. Ranking ties follow plan order. For uniform subsets, rank i (zero based) wins with probability C(n-i-1,k-1)/C(n,k). This yields exact expectations without enumerating subsets. Hits include all tied winners. Reported regret is the lost primary performance at the higher budget. Decompose secondary regret into the loss from pruning and the loss from choosing by the primary metric among survivors. Compare the same chosen method across outcomes using `chosen_values`.

Only a strict reduction in mean primary regret without fewer hits, a worse secondary set gap or single-model gap, or fewer required null wins merits another evaluation. The decision concerns the rule alone. Later winners use later VALID scores. Evaluate a finalized model separately.
