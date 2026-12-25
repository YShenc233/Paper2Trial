# 标注预算够不够

[English example](#label-support-at-a-fixed-budget)

当多个连续读数属于同一个事件时，把每秒看成独立标注会高估拿到有效样本的机会。`support` 对等长整块做有限总体计算，不需要重复训练。

## 六个块的例子

假设每块有 4 个时刻。六个块中四个从未开启，一个只开启了一个时刻，一个全程开启。训练要求至少两个开机时刻和两个关机时刻。在同样抽两个块的条件下，比较全池均匀抽样和两个分层各抽一个块。

| 方案 | 完全没有开机 | 任一类样本不足 | 满足两类要求 |
|---|---:|---:|---:|
| 整池随机 | 40% | 66.67% | 33.33% |
| 每层各一 | 0% | 50% | 50% |

均匀抽样的 15 种组合中，只有选到全程开启的块才合格，共 5 种。第二种方案必定见到开机，但仍有一半机会只见到一个开机时刻。分层按预先存在的可用信息定义。示例的层已经给定，真实研究不能先看目标标签再决定如何分层。

把以下内容保存为 `design.json`。一项 `[x, f]` 表示恰有 `f` 个块各含 `x` 个正例。

```json
{"split":"train","population_id":"demo-v1","capacity":4,"positive":2,"negative":2,
"designs":[
{"name":"uniform","strata":[{"draw":2,"counts":[[0,4],[1,1],[4,1]]}]},
{"name":"two strata","strata":[{"draw":1,"counts":[[1,1],[4,1]]},{"draw":1,"counts":[[0,4]]}]}]}
```

```sh
paper2trial --lang zh support design.json --out reports/support-01
```

打开 `support.html` 看风险，`support.json` 有期望值、各类不足概率、总体摘要、输入和结果摘要值。`support.verify(report, spec, pin=...)` 用另存的摘要值复核。重新运行需要新目录。

## 什么条件下可以使用

- 每层内部等概率、无放回抽取固定数目的块。各层抽取相互独立。按总体均分的排名分层也应先解决平分，固定最终成员。抽样只在一个批次内做一次。自适应多轮查询、相邻滑窗抽取、长短不同的块和任意不等概率抽取需要其他设计。
- 每个块只在一层。相互排斥的分层加起来必须覆盖完整总体。禁止抽取的块用抽取量 0 的分层表示。比较方案要有相同的总体直方图和相同的预算。程序无法仅凭直方图核实具体成员和样本可用时间，需另存分配依据及身份记录。
- 仅使用训练侧、事后可核查的完整标签计数。查询策略须先冻结。若新家庭只揭示少量标签，就不能直接拿隐藏的全量直方图预测成功率。这个诊断不保证拟合质量、泛化能力或部署性能。
- 每块样本数与总体大小各最多一千万，每个正负类门槛介于 0 和 128，至少一个门槛为正。预算 1 至 4,096 块，每个方案至多 4,096 层，最多比较 200 个方案。这些是计算开销限制。

## 计算依据

单层有 `n_j` 个块各含 `j` 个正例，抽 `k` 个块。展开乘积

    ∏ⱼ (1 + z tʲ)ⁿʲ

其中 `z^k t^a` 项的系数给出恰有 `a` 个正例的样本组合数。分别计算每层低于门槛的系数，跨层卷积，并除以各层组合数的乘积。负例对称处理。若正负门槛之和不大于总容量，两种不足事件不能同时发生。若门槛之和超过容量，则不足概率为 1。

算法使用整数计数，只在最终报告中转浮点。极端小数可能下溢，请看 `log10`、`impossible` 和 `certain`。表中严格为零表示该抽样设计下确实不可能。

## Label support at a fixed budget

Save the JSON above as `design.json` and run `paper2trial support design.json --out reports/support-01`. Each bin `[x, f]` represents `f` complete blocks with exactly `x` positive readings each. The example needs two positives and two negatives. A uniform two-block draw fails with probability 2/3. With one block from each predefined stratum the risk falls to 1/2, even though a complete miss becomes impossible.

This is a retrospective diagnostic on a fully counted TRAIN pool. Lock scores and memberships before revealing the labels. Use disjoint equal-capacity blocks, independent strata and uniform sampling without replacement within each stratum. A zero quota excludes a stratum from the draw, but it still belongs in the population. Matching histograms do not prove identical membership. Adaptive rounds and overlapping windows require separate treatment.

The implementation counts the lower tails of both classes by integer polynomial coefficients. Quotas, label definitions and a population identifier are part of the input fingerprint. Floating point probabilities can underflow. Check the log probability and the exact flags before inferring impossibility. The result says nothing about downstream model quality.
