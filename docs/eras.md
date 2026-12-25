# 训练数据覆盖了哪些时期？

同一编号的传感器可能在不同年份连接了不同设备。数据源、固件、量程或标注规程的变化也会改变样本含义。截取最早一小段训练数据虽然容易复现，却可能完全漏掉一个时期。先弄清实验要检验正常使用还是从未见过的变化。

## 两份小清单

下面是合成数据。两个 CSV 文件使用 UTF-8，字段和顺序固定。`blocks.csv` 中每行表示一个不重叠、观测完整的 TRAIN 数据块。`selected` 为 0 或 1，标出原先的训练子集。相同序列的块必须等长，可以隔开。

```csv
split,series,block,start,end,selected
train,meter,a,0,10,1
train,meter,b,10,20,1
train,meter,c,20,30,0
train,meter,d,30,40,0
train,meter,e,40,50,0
```

`periods.csv` 描述观测机制的有效时期。每段使用不同名称。同一设备回归时也请给新时期单独编号。时间范围用同一单位的整数，包含起点，不含终点。时间单位由调用方定义。真实日期先统一时区和时间精度。

```csv
series,regime,start,end
meter,old,0,25
meter,new,25,50
```

```bash
paper2trial --lang zh eras blocks.csv periods.csv --propose 1 --out reports/eras
```

`eras.html` 支持离线搜索和排序。`eras.json` 给出原抽样、总体分母、缺失时期、跨界块列表、可选建议和摘要。例中的 5 个块里，原方案抽到 2 个旧时期块，`c` 跨界，新时期 2 个都没有抽到。新建议在每个时期各选 1 块。删去 `--propose 1` 只做诊断。

- `omitted` 表示有完整训练块的时期在抽样时被漏掉。`unobserved` 表示总体里没有完整落在该时期内的块。
- `boundary` 是一部分与已知时期重叠，却没有完整归属的块。`unmapped` 是与所有时期完全无交集的块。二者都保留在总体和原样本分母中。
- `inspect` 提醒研究者检查缺口。命令成功执行只表示报告已生成。`covered` 也无法验证数据来源真实、标签足够、没有泄漏或各时期同等重要。
- 名额不足或完整块不够时，报告标明不可行。没有观测的时期不会得到虚构样本。命令不会改动任何训练计划、原数据或抽样文件。

## 建议怎样分配

各序列独立保留原名额 B。记第 i 个有观测时期的完整块数为 nᵢ，总和为 N。目标是最小化各时期名额 kᵢ 和理想值 B nᵢ / N 之差的平方和，约束为 1 ≤ kᵢ ≤ nᵢ 且总数等于 B。每组先分配 1 个，再选择边际代价 (2 kᵢ + 1) N − 2 B nᵢ 最小的可用组。每组边际代价递增，因此总能依次取到代价最小的可行增量。同代价按时期名确定顺序。

组内按种子、序列、时期和块编号的稳定摘要抽取，输入行顺序不改变名单。算法不接触标签。建议会排除跨界和未标注块，可能改变分布。强制每组至少一个也可能过采样极小时期。若希望估计原总体风险，另行设计采样权重。

## 研究边界

只提供当时已知的时间信息。前瞻研究中不得用后来获知的设备变更选择历史训练样本，不能跨越预测起点。做真正的零样本迁移时，应刻意保留目标时期缺席，记录原因。研究筛选效率时，可另外登记同预算的随机与分时期抽样。比较时固定验证期、初始化和优化步数，检查空模型、开机误差和最终排序。样本中的原始值、标签、完整周期和人群代表性需要分别验证。

## Audit train coverage over time

Use the two UTF-8 examples above. Every interval is half open and uses integer ticks. Within a series, the blocks are disjoint and have equal duration. All rows must be TRAIN. Supply an independent metadata timeline with a unique ID for each regime. Run the example without `--lang zh` for English. Only use information available before the prediction origin in prospective experiments.

`audit(blocks, periods, seed=1)` accepts iterables of dictionaries from `paper2trial.eras`. An optional proposal preserves each series budget and covers observed regimes when feasible. It minimizes the sum of squared deviations from proportional counts, excluding ambiguous blocks. A heap picks the least costly next slot across nondecreasing marginal costs. Omit the seed for a pure audit. Inspect omitted periods, missing support and boundary flags even when a proposal exists. Full regime coverage says nothing about event counts or label quality.

Keep the returned digest separately. `verify(report, blocks, periods, pin=trusted_pin)` recomputes the report from the two sources. A digest alone cannot establish the authenticity of metadata or prove registration time. For prospective evaluation preserve the original chronology. Never introduce future exposure to improve a score.
