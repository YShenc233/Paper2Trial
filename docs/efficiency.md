# 同卡并发训练后，怎样报告效率

并发可以缩短跑完整张实验表的时间，也会改变单任务运行速度。分别记录两套数字。

- **队列吞吐**用单位墙钟时间完成的工作量表示。注明同时运行的进程数、设备数、负载构成、计时起止和重试情况。不同模型消耗差异大时，按相同任务集比较总完成时间。
- **模型效率**在单个明确的测量环境中采集。记录设备、输入驻留位置、是否传回主机、精度、批量、预热次数和计时边界。保持模型输出语义一致。单设备上有其他工作重叠时，不以该次运行代表独占效率。

`efficiency` 是离线检查工具。它不启动训练，不读取模型权重，不需要深度学习依赖，也不读取预测结果。每份方案只用一个设备和一种计时范围。换卡、换精度或改输入传输方式应建立另一份方案。共享主机上的 CPU 用 `shared_cpu` 单列。进程数采样只能提供有限证据，不能证明在两个采样点之间绝无其他工作。

## 运行示例

下面的最小例子用 2 轮，每轮计 3 次，仅用于展示文件结构。实际研究应增加重复次数。保存为 `design.json`，使用真实的协议指纹、数据版本和软件环境替换示例值。

```json
{
  "protocol": "training-plan-digest",
  "device": "device-a",
  "environment": "one GPU, fixed driver and framework build",
  "data": "TRAIN subset, pinned order",
  "split": "train",
  "scope": "single_gpu",
  "clock": "synchronized serial wall time, input and output on device",
  "precision": "fp32",
  "rounds": 2,
  "cells": [
    {
      "model": "small-conv",
      "window": 256,
      "output": "sequence",
      "operations": [{"name": "forward", "batch": 1, "warmup": 2, "calls": 3}]
    }
  ]
}
```

```sh
paper2trial --lang zh efficiency design.json --out frozen
```

把命令输出的 `pin` 保存在独立记录中，并替换下方两处 `PLAN_PIN`。每轮对应同一主机时钟下的左闭右开区间，单位是纳秒。每个串行调用的时长单位是毫秒，剔除预热。示例数值为合成数据。第二轮存在重叠，可据此检查失败路径。

```json
{
  "plan": "PLAN_PIN",
  "sessions": [
    {"model": "small-conv", "window": 256, "round": 1, "device": "device-a",
     "start_ns": 0, "end_ns": 100000000, "processes": [1, 1],
     "timings_ms": {"forward": [2.1, 2.2, 2.4]}},
    {"model": "small-conv", "window": 256, "round": 2, "device": "device-a",
     "start_ns": 200000000, "end_ns": 300000000, "processes": [1, 1],
     "timings_ms": {"forward": [2.4, 2.3, 2.1]}}
  ],
  "interference": [{"device": "device-a", "start_ns": 250000000, "end_ns": 310000000}]
}
```

```sh
paper2trial --lang zh efficiency frozen/plan.json --observations recorded.json --pin PLAN_PIN --out checked
```

结果在 `checked/efficiency.html` 和 `checked/efficiency.json`。本例只有 1/2 轮合格，整组汇总留空，命令成功表示完成检查。程序化使用时还需检查 `summary.complete == summary.planned`。混入其他设备、改变调用次数、提交同一轮两次、出现非正数值或方案指纹变化会直接报错。对新记录使用新输出目录。

## Device timing audit

Save the two JSON examples as `design.json` and `recorded.json`. Omit `--lang zh` for English. Seal the grid first, store its pin independently, and replace `PLAN_PIN` in the observation file and audit command. The synthetic second round overlaps an external job. The report withholds its cell's summary even though the recorded process counts at the endpoints were both one.

Use a single clock and half-open nanosecond intervals. Include known competing sessions on the same device in `interference`, even if either endpoint falls outside a measurement. For a GPU, include compute process counts at both endpoints and any intermediate probes. Record counts while the measured context is active. A dedicated lease and an independent device log strengthen the evidence. Omissions and work that evades the probes remain possible. For `shared_cpu` omit `processes` and describe thread affinity and concurrent load in `environment`. CPU wall time has a different scope.

Each cell specifies one model, input length and output contract. Use separate operation names for batch sizes or timing boundaries. Submit serial call durations in milliseconds with warm-up excluded. Each round's item rate is the number of items processed divided by total measured call time. With at least 20 calls, the round P95 is the nearest-rank order statistic. For each complete cell the report gives the median of round medians, the median of available round P95s, the median item rate and the range of round medians. P95 remains empty for shorter rounds. Timing rounds measure variability on a device. They do not increase the number of independent training runs.

A successful audit command can report incomplete cells. Compare `summary.complete` with `summary.planned` and inspect each round's flags. Store raw measurements and any device logs separately. The plan pin detects changes to the declared configuration. It cannot establish that submitted numbers came from a particular machine or that measurements were made after the plan was registered.
