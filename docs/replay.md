# 两次平均误差都是 9，换训练数据与换评估数据分别影响多少？

把一套传感器留下的记录转成另一种采样方式，可能改变模型在训练时学到的规律，也可能改变评估时看到的难度。同一个对象上要训练两次，每个冻结模型评估两次。只报两套完整流程各自的平均误差，会把两种作用加起来。

[合成计划](../examples/replay-policy.json) · [八条合成观测](../examples/replay-valid.json) · [核心计算](../src/paper2trial/replay_audit.py)

| 训练用的记录 | 评估用原始记录 N | 评估用模拟记录 S |
|---|---:|---:|
| 原始 N | NN = 9 | NS = 10.5 |
| 模拟 S | SN = 10 | SS = 9 |

这里的 N 指希望评估的原样输入。S 指从历史数据模拟的输入。数值是两个站点的平均损失，越小越好。

- 从 NN 移到 SN，只换训练记录。原始输入上的损失增加 **1**。
- 从 SN 移到 SS，保持模型，只换评估记录。损失下降 **1**。若拿这个数字预估原始场景的损失，就低估了 1。
- 两项相加为 0。看原始列，原始训练更好。看模拟列，模拟训练更好。逐个站点检查，只有一个站点严格反转，另一个站点在原始列打平。

两个站点各自的评估差是 −3 和 +1。平均有符号差是 −1，平均绝对差是 2。删掉任一站点后可能改变方向。不能把这个合成例子当作实际部署的结论。

## 在离线环境复算

先单独保存计划指纹。第二条命令中的值只适用于随仓库提供的示例。换数据时使用第一条命令实际给出的 `policy_pin`。

```bash
paper2trial replay-lock examples/replay-policy.json
paper2trial --lang zh replay-audit examples/replay-policy.json examples/replay-valid.json --pin e227e7f6c201882bfb4b0e4c746e5772c9d1a725dfcd06bf5307f0bbd3f37626 --out reports/replay
```

用新目录保存。打开 `replay.html` 按列排序，脚本读取 `replay.json`。命令只读取本地文件，不触发训练。计划锁定指标、单位和种子。原始与模拟的定义、对应数据源、拟合预算和实现版本也要在实验前存档。需要检查代码来源时配合[绑定训练工程](bridge.md)。

## 替换成自己的记录

每个单位、每颗种子严格四条，`train` 和 `evaluate` 各在 `native` 与 `replay` 中选择。字段 `loss` 仅接受有限非负损失。方向固定为越小越好。单位可以是一座站点。同一站点的多个窗口应先按预设方法汇总，不能让采样更密的站点获得更多票数。所有种子使用相同的训练和验证样本、输入视图与预算。若每次随机抽取的数据不同，先分开计划。

每项记录要保存下列小写 SHA-256 指纹。使用固定的序列化规则，覆盖数据类型、维度、顺序、掩码和单位。

| 核对哪一种一致性 | 指纹字段 | 指纹应包含的内容 |
|---|---|---|
| 同一单位和种子的四格相同 | `support`、`target` | 训练样本与监督和权重，以及验证样本、真值和有效位置 |
| 同一单位和种子的四格相同 | `budget`、`order`、`initial` | 预算与训练配方、样本处理次序、初始化 |
| 每行一致 | `train_input`、`model` | 训练侧实际输入、冻结预测器的权重与推理状态 |
| 每列一致 | `input` | 同一验证视图中预测器可见的全部输入 |
| 每次读数 | `prediction` | 与有序目标对齐的预测 |

`split` 必须为 `valid`，`test_read` 必须为布尔值 `false`。缺失、失败、重复、记录冲突或计划不匹配时暂停比较，保留原失败记录。相同预测器对相同输入要给出同一预测，相同预测与目标要得到同一损失。随机推理须提前固定状态。相同的观测可以产生相同的指纹，工具不会为凑满四个不同结果而强行要求差异。

每个单位先平均种子，再平均单位。严格异号才计排名反转，平局单独处理。总览中的反转判断依据全体平均数。单个单位的反转数依据各自的平均数。二者可能不同。删一范围仅描述敏感性。若没有原样评估记录，单靠模拟记录不能填补它。

## Audit a replay of another observation process

Train once per row and evaluate each frozen predictor on both columns. Native training and validation give a loss of 9 in this synthetic example. Replay training raises loss to 10 on native inputs. Evaluating that model on replay lowers it to 9 again. Comparing the two diagonal cells alone hides the training cost.

Run the commands above with `--lang en`. Keep the first command's policy pin separately before collecting outcomes. The policy commits one lower-is-better loss, nonempty unit IDs and distinct nonnegative seeds. Supply a complete valid-only matrix under the same pin. See [the schema by example](../examples/replay-valid.json). The synthetic traces are placeholders for actual digests recorded by your runner.

| Output | Definition |
|---|---|
| `reporting` | SS − SN. Negative means that replay understates loss for the replay-trained predictor. |
| `training` | SN − NN. Positive means training on replay hurts on native inputs. |
| `total` | SS − NN. Equal to the sum of the two preceding differences before rounding. |
| `native_reporting` | NS − NN. Change the validation view for the native-trained predictor. |
| `replay_training` | SS − NS. Compare the training policies on the replay view. |
| `opposed` | The reporting and training differences have strictly opposite signs. |
| `reversed` | The two training policies switch rank strictly across validation inputs. |

Each quartet shares training support, validation targets, cost and recipe, initial state and sample order. The training input and frozen model must agree within rows, the validation input within columns. The runner supplies prediction digests. Repeated model and input pairs require identical predictions across the audit. Identical predictions on the same targets require the same loss. Preserve support, targets, budget and both views across seeds. All traces are lowercase SHA-256 strings. Hash complete, canonical representations, including masks, row order and inference state.

Each unit has equal weight after averaging seeds. Counts describe units. Omit-one limits are descriptive. Keep partial failures in the underlying ledger and defer the comparison until all cells are available. `fit_slots` describes the logical design. It cannot detect hidden retraining, verify the chronology of a plan, establish provenance or justify a causal interpretation. A missing native view cannot be inferred from the other three cells.

```python
from pathlib import Path
from paper2trial.populations import read
from paper2trial.replay_audit import verify

def check(report_pin):
    return verify(
        read(Path("reports/replay/replay.json")),
        read(Path("examples/replay-policy.json")),
        read(Path("examples/replay-valid.json")),
        pin=report_pin,
    )
```

Retain the output pin separately as well. For four independently fitted methods that share a trace, see [paired interactions](interaction.md).
