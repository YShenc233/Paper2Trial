# 标注预算按什么比例分配？

先确定要估计的总体均值。例如，先用冻结模型给每个窗口一个预测，再抽查少数窗口，按各层**总体占比**加回抽查残差的均值。层内独立均匀无放回抽样，成本按每个抽查窗口计。可以一次性打包采集的连续时间请先看 [spans](spans.md)。

```sh
paper2trial --lang zh ordinal examples/ordinal.json --out run/plan
```

例子含四层，每层有 100 个对象，至少抽 2 个，总共可抽 16 个。假设约束的是各层内真实残差**标准差**，按从低到高列出。相邻两层允许颠倒时，结果为 2、2、6、6。第二和第四层标准差相等、其余为零就能达到报告的最坏值 194/75。若完全相信顺序，则分配 2、2、3、9。若完全不知道顺序，则各分 4 个。

用 `ordinal.html` 向同事说明假设，用 `ordinal.json` 记录方案、入选概率、精确分数和最坏情形。先冻结方案，另行随机抽样。计算器不会读取标注或启动训练。排序假设可能在换家庭、换计量系统后失效。必须和简单随机抽样、直接估算风险、强分层方案比较。不可拿某次实测未超界证明顺序正确。已有标注用来选择层或排序时，应单独说明标注成本和推断条件。

## Estimand and scope

Estimate a finite population mean using a fixed prediction for every unit. Add the weighted mean of sampled residuals in each stratum, with weights $N_i/N$. Set predictions to zero for ordinary stratified sampling. Draw independently across strata by simple random sampling without replacement. All units have the same cost. The input lists strata in the prespecified order. Sizes and bounds are integers with $N_i\ge2$, $1\le l_i\le n_i\le u_i\le N_i$, $\sum n_i=K$. Use $l_i\ge2$ if estimating each variance from the draws. Cluster sampling, adaptive stopping and reuse of sampled labels in the predictor require separate analysis.

Let $S_i$ be the finite population residual SD with divisor $N_i-1$. For `finite=true` the design variance is
$$
\sum_i (N_i/N)^2 S_i^2 (1/n_i-1/N_i).
$$

Divide this by $(\sum_i N_i S_i/N)^2/K$ to get a scale-free objective. If all SDs are zero the actual variance vanishes and this normalization is undefined. The reference scale can differ from the best attainable integer variance, especially near a census. `finite=false` drops the finite correction and optimizes an upper bound.

## What can be out of order?

- `ranked` assumes $S_i\le S_j$ whenever $i<j$.
- `adjacent` requires the inequality only if $j\ge i+2$. Several disjoint adjacent pairs can reverse.
- `unknown` permits arbitrary nonnegative SDs.

These assumptions concern spread within strata. A rising mean or model confidence score cannot establish them. Report sensitivity to changing the order. The three feasible adversaries differ, so compare candidate allocations **under the same assumption**.

## Why the search is exact

Let $q_i=N_i S_i/\sum_j N_j S_j$. The normalized objective is the convex quadratic $K\sum_i q_i^2(1/n_i-\delta/N_i)$, where $\delta=1$ uses the correction. Decompose the SD vector into the sum of its positive level increments times the indicators of corresponding upper level sets. After multiplying by sizes and normalizing, $q$ is a convex combination of the size-weighted uniform distributions on these sets. Convexity bounds the objective by the largest value on one set. That value is attained by taking equal positive SDs there and zero elsewhere.

For ranked SDs every nonempty upper set is a suffix. With possible adjacent reversals, if the first member is $i$, every member from $i+2$ onward is mandatory and only $i+1$ is optional. For unrestricted SDs the simplex vertices suffice. This gives an attainable worst case
$$
\max_U K\,\frac{\sum_{i\in U}(N_i^2/n_i-\delta N_i)}{(\sum_{i\in U}N_i)^2}.
$$

To test for a solution **strictly below** a rational threshold, process strata backwards. For each used budget retain pairs of suffix costs $(C_i,C_{i+1})$, where $C_i=\sum_{j\ge i}c_j$ and $c_j=N_j^2/n_j-\delta N_j$. Adding $i$ tests $c_i+C_{i+1}$ and, if skipping a neighbor is allowed, $c_i+C_{i+2}$ with their respective set sizes. For arbitrary orders test $c_i$ alone. All future checks are monotone in the retained pair. Delete dominated pairs. For one fixed new count, the first feasible suffix in increasing total cost dominates all later feasible choices. A common denominator converts all checks to exact integer comparisons. The finite set of feasible values guarantees termination under strict improvement. The final failed improvement search establishes optimality. The report gives one optimum when several tie.

```python
import json
from pathlib import Path
from paper2trial.ordinal import verify, worst

spec = json.loads(Path("examples/ordinal.json").read_text(encoding="utf-8"))
report = json.loads(Path("run/plan/ordinal.json").read_text(encoding="utf-8"))
assert verify(spec, report)
print(worst(spec, [2, 2, 3, 9]))  # ranked allocation under adjacent uncertainty
```

`verify` reruns feasibility at the claimed value and checks the plan and witness. A digest alone cannot certify optimality. Tests compare small cases to exhaustive search. Use modest label budgets. The common denominator and nondominated frontier can grow with the admissible ranges.

## Background

[Pal and Maiti (1994)](https://doi.org/10.1524/strm.1994.12.2.195) already studied minimax allocation given a variance order. [Exact bounded allocation](https://www.sciencedirect.com/science/article/pii/S0167715220301322) also has an extensive history. This implementation documents its particular objective, neighbor uncertainty and verification procedure. No historical priority or downstream accuracy claim is implied.
