# 把候选接到已有训练器

## 先登记问题

`demo` 会生成一个最小的 `plan.json` 和 `records.jsonl`。在真实研究中创建独立目录。使用新的数据版本、评价样本、选优规则或训练预算时，重新登记协议并保留旧版本。

```json
{
  "question": "Can background suppression preserve sparse events?",
  "hypothesis": "A local background estimate reduces false power during inactivity.",
  "falsifier": "A recall drop or a worse active-state error vetoes promotion.",
  "control": "base",
  "methods": ["base", "local", "negative-control"],
  "cases": ["group-a", "group-b"],
  "seeds": [1],
  "primary": "mae",
  "directions": {"mae": "min", "recall": "max", "active_mae": "min"},
  "budget": {"updates": 500, "batch": 64, "selection": "lowest inner valid MSE"},
  "min_wins": 2,
  "min_gain_pct": 2,
  "tolerances": {"recall": 0.01},
  "relative_tolerances": {"active_mae": 2},
  "null_metric": "zero_mae",
  "min_null_wins": 2,
  "diagnostic_only": ["negative-control"],
  "safeguards": [
    {"name": "usable detection", "min_cases": 2,
     "bounds": {"recall": 0.60}, "gain_pct": {"active_mae": -2}}
  ]
}
```

数值只用于演示。在看结果前说明为什么这些阈值对任务有意义。`cases` 必须覆盖全部适用群体。不同输入信息或不同预测目标分开建表。`directions` 定义优化方向，`tolerances` 按指标原单位，`relative_tolerances` 按百分数。默认 `stage` 为 `exploration`，只接受一个种子。独立验证可以使用 `confirmation` 和预先固定的种子集合。

## 验证模块是否有效

假设不加门控时平均错 11 瓦，加了以后平均错 10 瓦。还需要知道，在同一批数据上，去掉这个模块的版本是否只错 9 瓦。遇到这种情况，完整方法虽然优于旧基线，门控本身仍缺少正贡献证据。

在新计划的 `methods` 里列出基线、完整版本和每个移除模块的版本。下面是一段示意字段，可合并到完整计划。若只想把对照用于诊断，也要将它们列入 `diagnostic_only`。

```json
{
  "control": "base",
  "methods": ["base", "full", "without_gate", "without_context"],
  "component_checks": {"full": ["without_gate", "without_context"]},
  "diagnostic_only": ["without_gate", "without_context"]
}
```

- 用同一任务、种子和配对标识逐一相减。误差越小越好时取消融减完整，召回越大越好时取完整减消融。每个对照单独算原单位的等权算术平均。只要一项均值不大于零就 `hold`。
- 缺记录、失败或指标不可用时记 `incomplete`。标识错配会直接报错。结果中列明所需和实际配对数、均值、最差变化、严格胜数和退步数。
- 例如两组分别少错 3 瓦、多错 1 瓦，均值改善 1 瓦，最差变化仍是负 1 瓦。若某一类家庭的退步不可接受，应提前另设保护条件。均值通过只满足这一道条件，其他门槛仍生效。
- 不指定必比消融的旧计划保留原指纹。新增要求应登记在新计划中，不回填已经观察过的结果。`replicate` 只代表值得在独立数据上复核。

## 保护关键群体

整体误差改善可能掩盖关键时段的失败。`safeguards` 的每条规则要求同一批案例满足全部限制。上例要求两组同时达到召回率 0.60 和开启时误差相对恶化不超过 2%。若一个指标只在 A 组达标，另一个只在 B 组达标，则同时达标的组数为零。`diagnostic_only` 中的方法可以用于解释结果，不能自动晋级。设负对照时也请在计划里明确其名称。

- `bounds` 使用原单位。方向为 `max` 时设下限，方向为 `min` 时设上限。边界值算通过。
- `gain_pct` 设有利方向的最低相对改善百分数。以对照均值的绝对值为分母。分母为零时无法计算。
- 同一案例先按预设种子取算术平均。任一受保护的指标在任一配对侧缺少值，结论为未齐。保留原分母，另外记录原因。
- 结果页给出通过组数，`review.json` 逐项列出通过、未齐和未达标的组。请在看结果前写下所有限制。事后追加的检查需要单独保存并标为回顾性分析。

## 训练器接口

```bash
paper2trial plan plan.json --out registration
```

每个 `jobs.json` 条目包含 `case`、`seed`、`method`、`split`、`plan` 和 `budget_id`。复制这些字段并按真实运行值填写其他字段。以下为接入你自己训练器时的示意代码。

```python
import json
from pathlib import Path

registration = json.loads(Path("registration/jobs.json").read_text(encoding="utf8"))
for job in registration["jobs"]:
    # Your implementation verifies the raw data and never opens a test loader.
    result = train_and_validate(job, registration["definition"]["budget"])
    record = {
        **job,
        "input": result.observable_contract,
        "target": result.target_contract,
        "train_id": result.training_block_digest,
        "valid_id": result.validation_block_digest,
        "test_read": result.test_was_read,
        "status": "ok",
        "seconds": result.wall_seconds_including_validation,
        "metrics": result.metrics,
        "unavailable": result.missing_reasons,
    }
    with open("records.jsonl", "a", encoding="utf8") as output:
        output.write(json.dumps(record, allow_nan=False) + "\n")
```

`train_and_validate` 由本地可信代码实现。保存每项作业时也记录实际算力、源版本、训练步数和数据版本。多进程时按作业原子写入，汇总后再调用 `review`。失败记录带原有作业字段、明确的 `test_read`、`status=failed` 和 `reason`。暂停作业使用 `stopped`。缺失的指标设为 `null` 并写原因，未知不填零。

```bash
paper2trial review plan.json records.jsonl --out reports/comparison
```

## 判断规则

- 独立核对是否存在输入或标签泄露。哈希验证依赖训练器如实提供字段。推荐在推理时打乱或替换标签，要求预测完全不变。正负样本必须一起进入评价。
- 先在每个案例内对齐种子，再取均值。样本标准差采用自由度 1。每个案例的有向相对改善为 `100 × 有向差值 / |对照|`。越小越好的指标取对照减候选，越大越好的指标取候选减对照。分母为零时保留绝对差，拒绝填相对分数。
- 保留完整分母、逐对结果、最差案例和缺失原因。对照和候选缺一项就不能作为完整比较。主指标可以整体变好而个别子组严重退化，必须检查每一行。
- `replicate` 表示达到预设复核线。应在独立数据、同等优化机会、同样输入和合适强基线下验证。`hold` 表示收益不足或触发保护条件。`incomplete` 要补查缺失、失败或未定义的相对改善。
- 单种子筛选不可估计跨种子稳定性。候选越多，越需要独立确认、报告尝试总数和多重比较风险。跨家庭结论以家庭为统计单位，时间序列按独立连续块评估。不要把重叠窗口当成独立重复。
- 一轮结束后只保留必要的协议、指标、代码版本、失败说明和复现入口。临时权重先核实后续评估及恢复依赖。此工具没有删除权重或管理 GPU 的权限。


## 验证短训练是否适合筛选

在两个独立目录各保存 `plan.json` 和 `records.jsonl`。下面用同一种子、相同观测和相同样本，比较更新次数不同的两份排名。两个案例仅演示格式。先预定全部方法和案例，避免只拿初筛赢家做回测。

```json
{
  "methods": ["base", "local", "negative-control"],
  "cases": ["group-a", "group-b"],
  "reference": "base",
  "metric": "mae",
  "top_k": 1,
  "min_tau": 0.5,
  "min_overlap": 0.5,
  "min_reference_wins": 2,
  "varying": ["updates"]
}
```

```bash
paper2trial --lang zh stability policy.json short long --out reports/stability
```

- 勾选的 `varying` 字段必须实际解释预算差异。每次只变化一个有物理意义的量，额外的元数据版本要注明。未声明的预算差异、不同的种子、案例或输入条件会阻止比较。
- Kendall τ-b 处理并列名次。前 k 名边界有并列时按比例分配剩余名额，两个集合的共享份额除以 k 得到重合度。选错代价使用较高预算主指标的原始单位，比较短训练冠军和后期最优方法，短训练冠军并列时取均值。
- 如果某个案例所有名次完全并列，或者缺结果，报告为 `incomplete`。参考方法打不赢既定空模型，或排序不稳定时为 `diagnostics_only`。这时可检查发散、泄露和算力成本，不能据此淘汰候选。`screen` 仍需独立验证。
- 此处的案例中位数是描述统计。相同家庭的不同设备、同一段数据上的不同窗口通常相关，不能当独立试验计算显著性。
