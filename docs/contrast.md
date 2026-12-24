# 在时间段之间复核同一个改动

模型只要少报难样本，就可能在展示出来的部分上降低误差。怎样区分它改善了完整预测，还是只改变了展示的样本？在看结果前，写下固定的候选、真正想改善的量、可能误导的辅助量，以及最强的简单解释。

## 先登记

准备两个[实验计划](experiments.md)。除 `budget.valid_percent` 和可选快照标识 `budget.pin` 外，所有字段相同。把完整验证序列划成例如 `[0, 20]` 和 `[20, 40]` 两个左闭右开区间。多个住户要在各自原始时间轴上切分并保留边界证据。在滑动窗口任务中，先划分再构窗，额外处理跨边界上下文、标签延迟和拟合统计量。

以下片段在你已经准备两个计划、尚未训练时运行。每个目录都含 `plan.json`。数值只作演示，换成适合自己任务且有实际意义的阈值。

```python
from dataclasses import asdict
from pathlib import Path
import json
from paper2trial.contrast import Contrast
from paper2trial.trials import Plan

plans = [Plan.read(Path(folder) / "plan.json") for folder in ("early", "late")]
rule = Contrast(
    candidate="allocated",
    endpoint="full_mae",
    proxy="reported_mae",
    plans=[p.pin for p in plans],
    rivals=["random", "strong_simple_rule"],
    min_wins=6,
    min_gain_pct=2,
    min_repeat_wins=5,
)
for plan in plans:
    rule.check(plan)
with Path("policy.json").open("x", encoding="utf8") as stream:
    json.dump(asdict(rule), stream, indent=2)
```

把计划、规则、原始索引摘要和训练代码版本一起提交到自己的版本库。将结果按[配对协议](experiments.md)写入对应目录的 `records.jsonl`。每条记录的 `train_id`、输入、目标、共同预算和用户增加的配对键必须相符。`valid_id` 必须区分不同区间。额外对照须与主对照互异且都存在于计划中。`proxy` 可省略。

## 后审查

```bash
paper2trial --lang zh contrast policy.json early late --out reports/repeat
```

- `contrast.md` 给人看，列出每段相对每个对照的终点及辅助指标中位变化。方向统一为正值表示更好。只改善辅助指标、只改善终点、二者改善和均未改善分列，不能互相代替。
- `contrast.json` 给程序读，包含每个案例的原值、差值、相对值、最差变化、原计划检查结果、失败和共同胜出集合。多个种子先在案例内求均值，时间段也不会扩大案例数。
- 每段主计划要通过自身检查。每个对照都必须同时达到终点的严格正中位改善、最低相对改善和胜出数。最后还要求在所有段、所有对照上都胜出的案例交集足够大。例如两段在 10 个案例里各胜 6 个，交集可能只有 2 个。辅助指标只供诊断，其提升不能替代终点。若写入原计划的保护规则，则仍受原规则约束。
- 分母为零的相对变化没有定义。原计划中任何任务失败或欠缺，或者比较指标缺失，都不能进入下一阶段。缺失不是零分。计划变更、重叠区间、身份复用、测试暴露直接报错。单段只能诊断。只有 `check_fresh_data` 提示值得追加新数据复核。
- 不同指纹不能单独证明真实样本没有重叠。开始前核对每个区间的实际来源和去重规则。若验证数据影响了迭代轮数，就应把这份分析称为开发期敏感性检查。反复评估同一套权重必须披露，时间段之间存在相关性。对照结论不能单独证明因果、领先或可发表。
