# 同样的标注时长，长片段会漏掉什么？

想买 32 秒完整标注，可以连续读 32 秒，也可以取 4 段 8 秒。在下面的例子里，两者预计都拿到 2 条正例。前者完全漏掉正例的概率为 50%，后者为 21.43%。正例集中在相邻位置时，抽样单位会改变风险。这个差异没有固定方向。

`spans` 用于已有档案和可用时间日历。它要求每个块内部连续、完整且大小相同。日历只提供完整块的起点，单位为非负整数秒，相对于同一个起点。准备日历时先断开数据缺口。如果分表是否在线在采购时未知，须注明使用了额外信息。以下操作都在本地执行。

## 先固定范围、时长和抽样名单

把下例存为 `calendar.json`。这里一块含 2 个读数，采样间隔 4 秒。从 0 到 40 秒有 5 块，从 64 到 96 秒有 4 块，区间右端不含。预算为 4 块。每次请求可取 1、2 或 4 块。直接传入相对时间可以避免暴露原始日期。

```json
{
  "population_id": "demo",
  "split": "train",
  "capacity": 2,
  "step_seconds": 4,
  "starts": [0, 8, 16, 24, 32, 64, 72, 80, 88],
  "budget": 4,
  "widths": [1, 2, 4],
  "edge": "left"
}
```

```bash
python -m pip install ".[sampling]"
paper2trial --lang zh spans calendar.json --propose 1 --out draw
```

请在仓库根目录执行安装命令。省略 `--propose` 时不需要 NumPy，只计算几何和期望成本。建议记录环境版本和输出的 `pin`。`draw/plan.json` 保存每个方案的请求起点，以及对应原始日历中从零开始的块下标。`draw/spans.html` 展示预算与可合并的次数。

1. 取所有宽度的最小公倍数，在每段连续记录内保留这么多块的整数倍。`left` 从左端取，`right` 从右端取。在本例中，左对齐会放弃 32 秒起的块。各方案共用同一组 8 块，保留范围外的块被抽到的概率为零。单独可用块数能提示比较引入了多少额外排除。
2. 将保留段切为互不重叠、等宽的请求。均匀打乱完整日历的块，给每个请求分配其中块的最早顺位，取最靠前的若干请求。每个宽度内部的请求可交换，所以边际上是等概率无放回抽样。不同宽度使用同一次打乱，抽样结果相关，未必相互包含。
3. 若有 N 个候选请求，取 r 个，候选中有 A 对按时间相邻，则任一相邻对同时入选的概率为 r(r−1)/[N(N−1)]。合并后期望段数为 r 减去 A 乘这个概率。N 为 1 时段数为 1。仅合并入选且实际相邻的请求。它描述档案调取成本，无法推算上门次数或硬件工时。

## 再检查训练池的漏标风险

使用已有完整训练标签做回顾性检查。两类标签数都要求至少 1。`calendar` 字段复制首次命令返回的日历摘要。`rows` 逐项给出日历起点及块内正例读数，必须精确覆盖日历，每个起点一次。请把以下示例存为 `counts.json`。

```json
{
  "split": "train",
  "calendar": "3a61d6e950218b7c8d5bbf4f0c373130ce20cc8b887b3058ab29e102799ca844",
  "positive": 1,
  "negative": 1,
  "rows": [[0,2], [8,2], [16,0], [24,0], [32,1], [64,0], [72,0], [80,0], [88,0]]
}
```

```bash
paper2trial --lang zh spans calendar.json --plan draw/plan.json --pin PLAN_PIN --labels counts.json --out check
```

把 `PLAN_PIN` 替换成自己第一次运行保存的 `pin`。程序会重新计算名单，核对日历和固定值。固定值用于发现变更，不能证明操作顺序或数据来源。`support.json` 对每种宽度分别调用[有限总体计数](support.md)。观察到的正例数与对所有可能抽样的期望分开保存。各方案在共同范围内等时长、等包含概率。块内相邻读数无需独立。

宽度必须互异且整除预算。日历最多 500,000 块，预算至多 4,096 块，每次至多 1,000 万个读数，每类最低支持门槛至多 128。工具不读取完整功率序列，无法自行检查块内是否有断档，也不会对时间之外的来源混合做推断。每个来源独立提供日历。不要把同一家庭的不同时段当成独立重复。

## Fixed time, different request lengths

Use `python -m pip install ".[sampling]"` in a clone. Copy the two JSON examples above. Run `paper2trial spans calendar.json --propose 1 --out draw`. Record the returned plan pin separately. Replay it with `paper2trial spans calendar.json --plan draw/plan.json --pin PLAN_PIN --labels counts.json --out check`. Omit the seed when you only need geometry and design probabilities.

Starts are nonnegative seconds from a common origin. Supply one source with complete, ordered, non-overlapping blocks. Split interruptions upstream. Each run is trimmed on the declared edge to a multiple of the least common multiple of request widths. All widths share this restricted population. Exclusions have zero inclusion probability. The seed generates one random permutation. The minimum rank in each disjoint equal-sized request is exchangeable within width, coupling designs with uniform marginals.

With N requests, r draws and A adjacent pairs, the expected run count after merging is r − A r(r−1)/[N(N−1)] for N greater than one. Adjacent selected requests can be coalesced only if the archive permits this. Compare both prices. This does not measure the cost of prospectively installing meters.

The retrospective file lists [start, positive readings] for every TRAIN block. It cannot enter proposal generation. Each width uses [exact support counting](support.md#label-support-at-a-fixed-budget) on its own request histogram. In the example the three widths all yield two expected positives, but the chances of finding none are 3/14, 1/2 and 1/2. A realized draw, a probability of sufficient labels and downstream accuracy answer different questions.
