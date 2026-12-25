# 规则相同，每个样本的配对机会一样吗？

适用于成对的训练扰动、对比学习和两样本混合。每轮将同一批偶数个训练样本均匀打乱，按相邻位置配成不相交的对。配对不合格就执行预先约定的回退，例如保留原样。若会反复重抽、改变采样概率、使用跨轮队列或按组抽签，请另算分布。

```sh
paper2trial --lang zh matching examples/matching.json --out run/pairing
```

[示例](../examples/matching.json)有 6 个样本，其中两个是需要关注的样本。第一条规则只允许其中 5 个彼此配对。一个关注样本有 4 个合格搭档，另一个永远没有搭档。单轮能配上的关注样本期望为 0.8，方差为 0.16。随机配 4 轮后，至少配上一次的不同关注样本期望为 0.9984。额外轮次只能帮到本来就有搭档的样本。

可以把少见事件定义为关注样本。`types` 每行依次是自身是否受关注（0 或 1）、合格的关注类邻居数、合格的其他邻居数、此类样本个数。无向，无自环。同一类只写一行。相同总体的不同规则必须使用相同样本和关注标记。工具会检查总数、度数的可实现性，无法单凭计数认定身份一致。单独保存生成图的代码和样本范围摘要。

`matching.html` 适合直接汇报，`matching.json` 含每轮和多轮总数的精确均值、方差，以及去重后的期望。重复命中、至少一次命中、实际输入改变和预测改善是四件事。若变换在满足约束时仍可能原样返回，可另加一条规则排除该类配对。

## Counting paired opportunities

The TRAIN population has an even size $n$. Eligibility is a fixed, symmetric relation. Each round draws a uniform perfect matching of **all** items, independently of other rounds. A forbidden pair has zero weight and is never redrawn. A uniformly shuffled array followed by adjacent pairing induces this law. The numbers describe the randomized design. They do not depend on observed model scores. Batch restrictions, dropped tails or fixed pairs across epochs can change the law.

Assign weight $w_e$ to an eligible edge and zero otherwise. Three quantities are reported.

| Field | Weight for an eligible edge |
|---|---|
| `eligible_pairs` | 1 |
| `flagged_pairs` | 1 if at least one endpoint is flagged |
| `flagged_items` | Number of flagged endpoints, 0, 1 or 2 |

Let $T$ sum the selected edge weights. Write $W=\sum_e w_e$, $Q=\sum_e w_e^2$ and $d_i=\sum_{e\ni i} w_e$. The probability that one edge appears is $1/(n-1)$. Two disjoint edges both appear with probability $1/((n-1)(n-3))$. Edges sharing exactly one vertex cannot appear together.

$$
E[T]=\frac{W}{n-1},\qquad
E[T^2]=\frac{Q}{n-1}+\frac{W^2+Q-\sum_i d_i^2}{(n-1)(n-3)}.
$$

To obtain the numerator for disjoint ordered pairs, start with $W^2$. Subtracting the squared incidence totals removes shared endpoints and removes self-products twice. Add $Q$ back once. Omit this second term for $n=2$. Subtract the squared mean to get the variance. For $R$ independent rounds the mean and variance of the sum both multiply by $R$. The JSON stores fractions for these moments.

An item with $D_i$ unweighted eligible neighbors has probability $1-(1-D_i/(n-1))^R$ of at least one eligible match. Sum this over flagged items to obtain the expected distinct count. For distinct eligible pairs, sum the same formula with degree one over eligible edges. Distinct counts use floating-point evaluations. A flagged rate is undefined when the flagged population is empty.

## What the input can establish

The rows are run-length counts of `[flag, flagged_neighbors, other_neighbors, multiplicity]`. They suffice for these moments. Within each group the degrees must describe a simple graph. Between groups the two sequences must describe one bipartite graph. The implementation checks Erdős–Gallai and Gale–Ryser inequalities at degree breakpoints, following [reduced degree criteria](https://arxiv.org/abs/1205.2686). A population name is a user assertion. Aggregate counts alone cannot verify a particular graph or joint covariance between two rules. Supply no identifying labels, secrets or private records in the name.

The [tests](../tests/test_matching.py) enumerate every matching of small example populations and compare the means, variances and expected coverage. They also enumerate small simple and bipartite graphs independently to check the input criteria.
