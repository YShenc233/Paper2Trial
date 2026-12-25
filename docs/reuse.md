# 反复查看相同验证记录，累积了多少新证据？

切换训练预算或窗口可以检验一个机制在不同条件下能否复现。反复查看同一批验证单位也会让下一步设计适应这些单位。`reuse` 统计已登记历史中重复的坐标，保留每组原判定。无需合并指标，不估计显著性，也不读取测试集。

## 两次比较的小例子

第一次在对象 H 的 [0, 10) 上验证，第二次在 [5, 15) 上验证。组内可以有多种子、方法、重叠窗口，以及不同的案例名称和验证指纹。两组覆盖分别为 10，合计 20。去重后共 15，其中 5 个坐标被两组共用。如果再对 [5, 10) 重复一次，共用的坐标仍只有 5，累计重复量从 5 变为 10。

用两个已有的 [实验目录](experiments.md) 和一份清单。每个目录必须包含 `plan.json` 与 `records.jsonl`。用实际保存的计划指纹、方法名、案例和验证指纹替换示意值。

```json
{
  "schema": 1,
  "measure": "sample",
  "studies": [
    {
      "name": "short",
      "plan": "PIN_A",
      "focus": "candidate",
      "cases": {
        "weekday": {"axis": "meter-v1", "valid_id": "split-a", "ranges": [["H", 0, 10]]}
      }
    },
    {
      "name": "long",
      "plan": "PIN_B",
      "focus": "candidate",
      "cases": {
        "second": {"axis": "meter-v1", "valid_id": "split-b", "ranges": [["H", 5, 15]]}
      }
    }
  ]
}
```

在读数前尽可能先锁定顺序和坐标约定，保存独立副本和清单指纹。历史补录要注明时间和依据。

```bash
python -c "from pathlib import Path; from paper2trial.populations import read; from paper2trial.trials import digest; print(digest(read(Path('history.json'))))"
paper2trial --lang zh reuse history.json run-a run-b --pin MANIFEST_DIGEST --out reports/history
```

- `measure` 写明坐标单位，例如原生采样点、毫秒、图像或文档。离散记录可使用共享序号的 [i, i+1)。每个对象需使用稳定的全局标识，例如队列名和匿名个体号。
- `axis` 区分坐标系与要审计的观察单位。换模型、窗口、种子、目录名时保持轴不变。如果两个任务共用原始数据，可另做一份投影到共同原始时间轴的审计。先统一坐标，不要直接比较不同采样率的行号。不同轴上相同对象仍计为同一对象。轴之间未推断重叠。
- 所有区间左闭右开，使用非负整数。以实际评估记录为准，标出缺口。逐案例提供完整映射。所有成功记录必须匹配对应 `valid_id`。复用同一指纹且坐标冲突会失败，换指纹仍会算重叠。工具不能发现用户遗漏或错误提供的映射。
- 每份计划只提交一次。要汇总同一计划的多个种子，请先在一组完整记录中登记。`focus` 必须是符合晋级资格的预先登记候选，不能选对照或诊断项。原有的 [配对检查](tradeoffs.md) 仍生效。需要源码校验时另用 `tradeoffs --project`。
- 工具仅统计日志中可观察到的查看机会。任何成功记录均算暴露，即使只有诊断或未配对数据。失败、停止、缺失按原样计数，未留下成功记录的查看无法得知。完整配对计数指所有种子都有成功行，指标缺失仍以原判定为准。

## 人与 AI 怎样使用

`reuse.html` 按清单显示每组的主比较、登记决定、被查看的案例数和与先前出分组的重叠长度。组内同坐标先求并集。历史越长，简单累加的证据数量越容易误导。清单应包含失败的探索和负结果。第一组也只表示在此清单中首次出现。

`reuse.json` 另含每个案例和每个对象的交集长度、不同轴、相邻间距、遗漏记录和输出指纹。`length_by_study_count` 把被使用 1 次、2 次、3 次等的坐标长度分开，使用扫描线独立核对总长度。调换清单顺序会改变新增量的归属，保持最终直方图不变。

| 字段 | 解释 |
|---|---|
| `totals.gross` | 每组覆盖并集的长度之和 |
| `totals.distinct_coordinates` | 所有组全部坐标的并集长度 |
| `totals.prior` | 每次与先前观察并集的交集，重复使用三次贡献两个单位 |
| `totals.repeated_coordinates` | 至少两组使用的不同坐标量，每个坐标只计一次 |
| `within_study_excess` | 每组各案例内部去重后的长度和相对该组并集的超额 |
| `joint` | 该组原阈值下同时满足主获胜和其他要求的核查，不跨组求平均 |
| `guidance` | 未出分时检查日志，有对象复用时考虑新对象，其余情况核对清单以外的验证历史 |

**边界**　在一次拟合内判定训练数据与验证数据重叠，请用 `populations`。这里核对多次查看。没有读数重叠也不证明统计独立，未更换家庭、来源、设备或预训练数据时尤其如此。指纹帮助复算，不认证提交者。锁定新协议时要区分重复开发验证、独立确认和最终报告。

## English summary

Use the manifest and commands above to audit multiple validation studies in a declared order. Include unsuccessful research directions. Within each study, every successful row counts as exposure, including controls and diagnostics. Union coordinates before intersecting them with prior studies. Equal IDs must denote equal support. Renaming a case or changing an ID cannot hide coordinate reuse. Explicitly align the coordinate systems before comparison.

Check the HTML table, inspect the coverage multiplicity histogram in JSON and retain the original paired reviews. The study order assigns first appearances. It cannot establish chronology or statistical independence. Missing observations, unlisted studies and incorrectly mapped identities remain blind spots. For train–validation overlap within a fitted case see `populations`.
