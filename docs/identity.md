# 哪些方法实际得到了同样的结果？

名称、选择的数据、训练后的参数、模型输出和评分是不同层次的记录。在同一任务、同一种子上分别比较，才能定位哪些干预没有起作用。

```bash
paper2trial --lang zh identity run/binding --project ./trainer --trace forecast --upstream selection --kind predictions --out identity-check
```

输入为已完成的 `bind` 实验，目录中有 `binding.json` 和 `records.jsonl`。`--project` 指向绑定时的实现目录。命令先核对代码、计划、成对条件和全表状态。缺任务、错误状态、混用实现、测试集记录、缺少指纹都会阻断检查。没有额外标签时不补造观测。原始记录、门槛和实验判定保持不变。

## 记录什么

给每个回调结果添加两个顶层小写 SHA-256 字段。下例用于稠密数值数组。用稳定的样本顺序、统一单位和同一评估掩码。不要把日期、方法名或时间开销混进预测指纹。指纹不需要保存模型或逐时刻输出。

```python
from hashlib import sha256
import numpy as np
from paper2trial.trials import digest

def prediction_id(values, ordered_target_ids, mask, unit):
    x = np.ascontiguousarray(values)
    keep = np.ascontiguousarray(mask, dtype=np.bool_)
    if x.dtype.kind not in "fiu" or x.shape != keep.shape or not np.isfinite(x).all():
        raise ValueError("Expected a finite numeric array and a mask of the same shape")
    return digest({
        "shape": list(x.shape), "dtype": x.dtype.str, "ids": list(ordered_target_ids),
        "unit": unit, "mask": sha256(keep.tobytes()).hexdigest(),
        "values": sha256(x.tobytes()).hexdigest(),
    })

# Inside your own observation callback, using JSON-compatible identifiers
# row["selection"] = digest(sorted(selected_ids))
# row["forecast"] = prediction_id(pred, target_ids, eval_mask, "W")
```

`--trace` 指定最终比较字段。`--upstream` 可选，用来比较样本、路径等上游记录。样本集合与顺序不同，若顺序会影响学习，请额外保留顺序指纹。不要把两种定义放在同一列。使用 `--kind predictions` 时，应确保该字段覆盖计算主指标所需的全部预测，比如区间的两个端点。若只能记录中间特征或点预测而主指标涉及其他量，请用默认的 `artifact`。

## 怎样判断

`identity.html` 提供方法对照。`identity.json` 另含逐格结果、全表同组名单、主指标冲突位置和可供复核的指纹。逐格去重数等于每个任务与种子内不同指纹数之和，不能当作独立重复数、训练次数或有效样本量。全表同组要求在每个格子都相同。同一任务若只有部分种子匹配，会另外标记。

- 上游相同、下游不同，优先检查权重、批次、初始化、损失或输出决策。
- 上游不同、下游相同，检查回退、零梯度、饱和、无效开关及实际激活条件。
- 指纹不同而主指标相同，只能说明分数打平。指纹相同但主指标不同，建议核对对齐、掩码、单位和评估定义。缺分数另计。
- 只在数据中观察到相同，无法证明两个算法处处等价。严格字节比较也会区分数据类型、正负零和数值舍入。保留原有方法，另报实际触发的干预。

检查文件完整性时，把初次输出的 `pin` 独立保存，再调用 `identity.verify(report, folder, project, pin=saved_pin)`。框架只能核对已记录的内容，无法恢复未保存的预测或独立证明采集过程。

## Compare recorded identities

Use `--lang en` with the command above on a complete bound validation run. Supply the source root, a per-method SHA-256 field and an optional upstream field. The example hashes a finite numeric array, its shape and dtype, the ordered target IDs, a mask and units. Log the full prediction required by the primary metric. Use the default artifact mode when your trace covers only a partial output. A predictions audit flags a score discrepancy on an identical trace for investigation.

One cell is a specific case and seed. Whole-matrix groups match in every cell. A per-cell count measures recorded diversity, independently of the number of fits. This cannot establish independence or equivalence on new data. Differences in precision, masked values or signed zeros can also change byte-level digests. Preserve all controls and decisions. Use `identity.verify` with the separately held original pin to recheck sources and results.
