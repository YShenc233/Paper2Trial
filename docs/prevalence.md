# 整体损失下降，事件发生时也更准吗？

设某个传感器 1,000 次读数中只有 10 次出现故障。比较同一批开发样本上的两个模型，Brier 分数越低越好。

| 情形 | 样本数 | 对照 | 候选 | 对照减候选 |
|---|---:|---:|---:|---:|
| 无故障 | 990 | 0.022 | 0.012 | +0.010 |
| 故障 | 10 | 0.240 | 0.330 | −0.090 |
| 全部 | 1,000 | 0.02418 | 0.01518 | +0.009 |

候选在多数读数上更准，故障发生时却更差。固定两类误差，把故障占比记为 `q`，候选的平均改善为 `(1−q) × 0.010 − q × 0.090`。故障占比达到 10% 时优势归零。这个零点只用来检查结论对类别组成的敏感性。

## 运行与复核

从仓库根目录执行，选择空的输出目录。

```sh
paper2trial --lang zh prevalence examples/prevalence.json --out report
```

打开 `report/prevalence.html`，拖动滑块查看同一假设占比下哪些比较发生翻转。搜索和排序不会改变汇总分母。程序同时写出 `report/prevalence.json`，包括输入摘要、结果摘要、每个比较的计数与改善、零点分数和区间判断。复核时用原始输入和单独保留的 `pin` 调用 `paper2trial.prevalence.verify(report, spec, pin=pin)`。

[合成输入](../examples/prevalence.json) 中的三个比较在各自实测占比下全部改善，其中一个对事件的预测变差。在 0% 至 50% 的区间里，两个比较出现翻转，整体等权结果仍始终为正。阅读汇总时也要查看单项。

## 输入约定

- 只接收 `TRAIN` 或 `DEVELOPMENT`。调用者应在分析前锁定事件定义、模型、比较对象、切分、缺失掩码和场景区间。禁止用测试结果选择模型。
- `range_ppm` 是两个闭区间端点，单位为百万分之一，`500000` 表示 50%。所有比较共用一个场景占比。
- `case` 须唯一，`unit` 表示需要等权的单位。先在单位内对比较取等权平均，再对单位取等权平均。实测改善使用各比较自己的占比，场景改善使用指定的共同占比。
- `background` 与 `event` 分别记录真实事件未发生和发生时的 `count`、`reference` 和 `candidate`。两个模型必须覆盖同一批样本。输入为非负、可逐样本求平均且越小越好的损失，如绝对误差或 Brier 分数。不能直接填入 F1、RMSE 等非线性汇总量。工具不能从均值还原配对关系。
- 计数为零时两个均值均填 `null`。缺少场景所需的任何一类时保留该行，相关汇总也留空。纯背景或纯事件端点只要求对应一类有数据。

区间内始终严格正、严格负、始终相等、仅在一个端点相等、正负翻转、数据不足分别记为 `win`、`loss`、`tie`、`touch`、`reversal` 和 `unsupported`。JSON 使用读入数值的十进制表示进行有理数运算，滑块显示为近似值。输入均值的舍入误差仍会影响零点。场景结果不能推断真实事件率、校准效果、统计显著性或部署性能。

## When a lower loss hides worse event detection

Run `paper2trial --lang en prevalence examples/prevalence.json --out report` from the repository root. Use an empty destination. Open `prevalence.html` offline and move the slider. Keep `prevalence.json` and an independent copy of the printed pin for verification.

Use paired TRAIN or DEVELOPMENT samples. Freeze the event definition, predictions, masks, cases and interval first. Each unique case has a unit and two strata defined by the true event. Supply a shared count and two mean per-example losses in each stratum. Absolute error and Brier score work. F1 and RMSE cannot be mixed this way. The tool cannot check pairing from means. Zero counts require two nulls. Missing strata remain visible and invalidate aggregates wherever those strata are needed.

Gain equals reference loss minus candidate loss. At event rate `q` the scenario gain is `(1−q) × background_gain + q × event_gain`. The closed range uses integer parts per million. The observed gain retains each case's own rate. Scenarios use a common rate across all cases. Both summaries give equal weight to cases within a unit, then equal weight to units. Filtering the display leaves these weights intact.

In the synthetic example all three cases improve at their observed rates. One gets worse on events. At station A east the gain switches sign at 10%. Two cases reverse over the requested range even though the equal-unit gain stays positive. Check the exact crossing fractions in JSON for the supplied values. Input rounding still matters. The scenario holds conditional errors fixed and estimates neither future event rates nor statistical significance.
