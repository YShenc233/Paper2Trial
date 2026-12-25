# 同一个改动在两组对照中方向相反吗？

假设有两套预测器。每套各跑两次，一次按采样概率加权，一次每个样本等权。如果两套模型都拿到相同的标签，改用等权分别能带来多少收益？在多少项任务里，一套变好、另一套变差？

```bash
paper2trial --lang zh interaction run/binding --project ./trainer --arms tree_ipw tree_equal net_ipw net_equal --match selection --unit home --out comparison
```

这是命令格式示例。把四个名称换成你在同一份实验计划里登记的四个方法。每条成功观测可包含如下额外字段。

```python
from paper2trial.trials import digest

row["selection"] = digest(sorted(label_ids))
row["order"] = digest(ordered_training_ids)
row["home"] = home_id
```

当每个样本有稳定、唯一的编号时，上面的 `selection` 表示保留重复次数、忽略顺序的名单。如果还要保证处理顺序相同，加上 `--match order`。与 [identity](identity.md) 一样，指纹的内容由训练程序定义。指纹可以核验记录是否一致，研究者还需检查训练器是否如实记录。

## 如何解释

1. `--arms` 接收左组改动前、左组改动后、右组改动前、右组改动后。核对全部登记源码和完整的验证集观测，按任务和种子检查所有匹配字段。任一条件不成立就报告错误。
2. `--metric` 默认为计划的主指标。先对一个任务的各个种子取平均，再以改善为正方向计算差值。例子中，MAE 从 10 降至 8，左组改善 2。另一套从 25 升至 27，右组改善 −2。两组改善量之差为 4。相对改善分别为 20% 和 −8%，差 28 个百分点。
3. 每个任务分别计算两组改善量之差，再对任务取中位数。比较的两组各自用自身改动前的值做分母。基准不为正时，对应百分比及相关汇总留空，保留绝对量。方向相反要求严格一正一负。微小浮点差也可能造成反向，结合数值大小判断。
4. 可选的 `--unit home` 按家庭等上层单位聚合。每个任务的分组字段要在所有方法和种子中相同。先在组内平均各项任务的改善量，再让每组占一票。如果两个电器来自同一家，家庭汇总不会给这家两票。分组只改变统计口径，不保证独立性。

在 `interaction.html` 查看按列排序的结果。`interaction.json` 包含逐种子值、任务和上层分组、指纹及完整输入摘要。比较无法识别未登记的干预差异，也不提供显著性检验。即使两组结果反向，也需要进一步固定特征、目标和训练成本。原实验的决策保持不变。

## Paired interactions

Supply four distinct methods in the same complete bound run, ordered as left before and after, then right before and after. Choose one or more SHA-256 fields with repeated `--match`. The example above holds the multiset of labels fixed. A second digest can match order when that is part of the question. The runner owns the meaning and accuracy of each trace.

The audit checks sources, replays the registered review and requires every observation to be successful. It checks the extra matching fields in each quartet for each seed. Choose a registered `--metric` or keep the primary metric. Direction comes from the plan. A positive gain represents improvement. The difference is the left gain minus the right gain, computed within each case after averaging seeds. The report gives a median of paired differences. Percentage gains use separate, strictly positive denominators. A missing percentage disables that aggregate rather than removing its case.

Optionally give a unit field such as a site identifier. Each site gets one vote after averaging its case gains. The JSON file preserves individual seeds, the before and after means, trace values and all paired changes. Strict opposite signs count as a reversal. Inspect magnitudes near zero. The summary has no independence assumption, causal interpretation or automatic effect on the registered decision.

To verify a saved report against the same implementation and observations, keep the printed pin separately.

```python
import json
from pathlib import Path
from paper2trial.interaction import verify

def check(expected_pin):
    report = json.loads(Path("comparison/interaction.json").read_bytes())
    return verify(report, Path("run/binding"), Path("trainer"), pin=expected_pin)
```
