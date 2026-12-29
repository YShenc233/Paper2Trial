# When the meter changes the answer · 读数方式会改变结论吗

[中文](#两个先检查的问题) · [English](#two-questions-before-training) · [Home](../README.md)

## 两个先检查的问题

两格分别是 0 W 和 160 W。两次都没落进 40–120 W，平均值 80 W 却落进了区间。用平均值定义开机，这一块的电量会全部被算到开机期间。因此即使两种标签的总次数相同，也要逐块对照。功率区间标签只是计算约定，判断压缩机的真实状态还需要独立依据。

另一个问题出现在分表中途掉线时。假设某户只看到一个时刻，候选模型少错 2 W。另一个时刻没有真值，两模型预测相差 5 W。把这两个时刻一起算，候选可能多错 1.5 W，也可能少错 3.5 W。写论文时应把这两种可能都交代清楚。

| 想知道什么 | 先登记 | 再检查 | 结果 |
|---|---|---|---|
| 换标签定义会翻转多少次 | [采样与功率区间](../examples/label-policy.json) | [逐格功率](../examples/label-valid.json) | `labels.html` 与 `labels.json` |
| 缺的真值能否改变胜负 | [两组预测和时刻](../examples/gap-forecast.json) | [有缺口的分表](../examples/gap-valid.json) | `bounds.html` 与 `bounds.json` |

### 直接运行 · Run from an installed checkout

以下是合成数据。真实项目先保存锁定命令返回的指纹和时间记录，之后才打开开发集读数。每次报告使用新目录。中文和英文任选其一。Both examples are synthetic. Use a fresh output directory, retain the original lock and its timestamp, then open the readings. Switch `--lang zh` to `--lang en` for English.

```sh
python -B -m paper2trial --lang zh label-lock examples/label-policy.json
python -B -m paper2trial --lang zh label-scale examples/label-policy.json examples/label-valid.json --pin 9e0838e19b1d09f5c1d7b67d5cfc3803b72cf83fbe73ecabf64fda53d592fed7 --out reports/labels
python -B -m paper2trial --lang zh gap-lock examples/gap-forecast.json
python -B -m paper2trial --lang zh gap-bound examples/gap-forecast.json examples/gap-valid.json --pin dbf88709691c7df4039423721f08654282a83889bb7a12d6c6a2324015e9d64e --out reports/gaps
```

### 功率标签示例 · Example A

| 站点 A 的四格功率 · W | 任一格在区间内 · Any hit | 均值在区间内 · Mean hit |
|---|:---:|:---:|
| 0, 80, 0, 0 | ✓ | — |
| 0, 160, 160, 0 | — | ✓ |
| 40, 120, 40, 120 | ✓ | ✓ |
| 20, 0, 0, 0 | — | — |

- 两侧各有两次命中，实际有两块结论相反。站点 A 的另外一个完整长度块有缺失，另有一格短尾。站点 B 的一块全部为零。合计完整 5 / 6 块，尾段另列。按站点等权的差异率为 (50% + 0%) / 2 = **25%**。按块混算会得到 40%。
- 均值落在区间的整块电量占 A 的 640 / 740。B 电量为零，因此覆盖全部站点的平均电量占比为 `null`。缺失会改变可比较的块，查看差异率时请一并看覆盖率。覆盖率以可分出的整块为分母。
- 每段用 `start` 表示首格编号，覆盖左闭右开区间 `[start, start + count)`，单位是格。相邻两段也各自重新分块。两端功率都算命中。输入优先使用等时区间平均功率，电量为功率和乘每格秒数再除以 3600。若输入是瞬时采样，Wh 仅为矩形积分估计。两条规则都不会把缺测补成零。

### 缺测示例 · Example B

| 站点 · Unit | 已观测收益 · W | 全部登记时刻的范围 · W | 再缺几条才失去正下界 | 最短掉线跨度 · 格 |
|---|---:|---:|---:|---:|
| A | +3 | [2, 2.5] | 2 | 6 |
| B | +2 | [−1.5, 3.5] | 0 | 0 |
| 等权 · Equal units | +2.5 | **[0.25, 3]** | — | — |

每格收益等于第一种预测的绝对误差减第二种的绝对误差。真值缺失时，由三角不等式，这个差至多为两预测之差的绝对值，最少是它的相反数。设已知收益之和为 G，缺测处两预测距离之和为 R，登记格数为 N，则每户的区间为 **[(G − R) / N, (G + R) / N]**。未登记的钟点不进入 N。每个缺失真值可独立取任一预测值时，两端都能达到。

A 的已知读数在第 0、5、10 格。若去掉第 0、5 格就失去正下界，连续掉线从第 0 格起需要覆盖 6 格。按条与按时长是两个最小化问题。两项都针对单户。总体下界为正仍可能有某户变差。区间只适用于当前预测和登记范围，无法保证未来、重训或改变测量流程后的结果。

## Two questions before training

**Did averaging move the label?** A pair of 0 W and 160 W has a mean of 80 W. A closed band of 40–120 W includes the mean and neither reading. The energy in mean-positive blocks can cover 100% even with no fine hits. In Example A both rules mark two blocks at site A, with two disagreements. Site B has one zero block. Equal-site disagreement is 25% and pooled coverage is 5/6. Zero energy at B leaves the equal-site energy share undefined. Check block coverage alongside disagreements.

**Can missing readings erase the lead?** Freeze both predictions at every registered tick. Positive gain favors the second method. Sum known absolute-error reductions into G and absolute forecast differences at missing ticks into R. The triangle inequality gives the sharp interval **[(G − R) / N, (G + R) / N]** per site with N registered ticks, allowing each missing truth to equal either prediction independently. Average the endpoints across sites. In Example B the average gain remains positive even though site B can lose.

Erasing an observed label costs its gain plus the absolute forecast difference in the lower-bound numerator. Sorting these nonnegative costs gives the minimum count. A sliding window finds the shortest outage in physical ticks, breaking ties by earliest start. Gaps between registered segments contribute to elapsed time only. Site A needs two labels or a six-tick span. These are separate per-site questions. Bounds apply to fixed predictions on registered support. They carry no sampling confidence level or future guarantee.

### Input contract · 数据约定

- Use `train` or `valid` only. Provide nonnegative finite watts. Use `null` for missing observations and supply both forecasts everywhere. The pin checks content. A timestamped record kept separately can establish ordering. A partition label alone cannot prove data provenance.
- Use nonnegative integer tick indices and half-open segments. A tick lasts `period_s` seconds. Every segment restarts blocking even when adjacent. Partial tails are counted separately. Block statistics condition on fully observed blocks. A missing denominator yields `null`. Energy uses equal-duration interval means. Instantaneous readings give rectangle estimates.
- Comparisons use exact ratios of the parsed numbers. JSON decimal inputs pass through binary floating point. Interval endpoints round outwards for display. For scale-dependent prediction errors see [the paired energy audit](energy-scale.md).
- 输入仅限训练和开发验证。缺失真值填 `null`。指纹校验内容，数据来源、读取顺序与登记时间还需要外部记录。相对判定按解析后数值的精确比值计算，边界向外舍入。详见[实现](../src/paper2trial/gap_bounds.py)和[标签回归测试](../tests/test_label_scale.py)。
