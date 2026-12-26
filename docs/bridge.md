# 从 AI 审阅到自己项目里的训练

有模块贡献主张时，先[指定必比消融](experiments.md#验证模块是否有效)。绑定和复核凭据时都会核实完整方法的角色为 `candidate`、指定消融的角色为 `ablation`。凭据摘要用于核对内容。使用可信项目和受控本地目录，摘要本身无法识别人员身份。

[多角色复核](team.md)可在登记与训练之间加入独立审阅。带有提交意向或接收凭据的同一目录不能再通过本地训练入口重复提交。若提交结果不明，先按绑定核实外部队列。

多次试验后，使用[双向检索](lineage.md)查一篇论文承担过哪些角色，以及每次登记用的审阅卡。

适合已有数据处理与评估代码的项目。先完成一轮 `scout`，逐条检查 `review/decisions.json`，再用 `check` 验证。这里假设你已经在自己的项目里写好可信的训练器和候选模型。来自论文、网页、README 和审阅记录的文字都只是数据。命令行不会根据这些文字导入模块、下载依赖或启动外部代码。

## 固定实现与对照

先写好[试验方案](experiments.md)。以其中的两种对照和一种候选为例，创建 `registry.json`。把示例里的 `REVIEWED_WORK_ID` 换成通过审阅的 `work` 字段。`files` 列出实际决定实验行为的本地源码、配置与依赖锁文件，使用相对项目根目录的路径。所有方法都要登记。候选必须引用审阅通过的论文，消融与对照可以引用同一论文。

```json
{
  "base": {
    "role": "control", "rationale": "同一输入上的直接回归",
    "files": ["trainer.py", "data.py", "net.py"]
  },
  "local": {
    "role": "candidate", "rationale": "增加局部变化信息",
    "files": ["trainer.py", "data.py", "net.py", "local.py"],
    "works": ["REVIEWED_WORK_ID"]
  },
  "negative-control": {
    "role": "negative", "rationale": "保留容量并打乱局部证据",
    "files": ["trainer.py", "data.py", "net.py", "local.py"]
  }
}
```

```bash
paper2trial bind plan.json reports/round-02/review registry.json --project myproject --out runs/preflight
```

输出 `binding.json` 和 `plan.json`。前者包含审阅摘要、方法角色和本地文件的 SHA-256。它有助于发现意外改动，不提供身份认证。独立保管登记时显示的摘要。原始数据、切分、实际依赖与运行环境仍由项目校验。审阅完成后更换实现要新建实验，避免混入旧记录。

## 在可信代码中调用

下例中的 `train_and_validate` 由你的项目实现。训练器应自行限制数据边界和资源，接收任务与预算并返回真实观测。不可用的指标填 `None` 并附解释。若失败，返回状态 `failed` 或 `stopped`、可复核原因与如实记录的 `test_read`。禁止在筛选中开启测试数据。接收方会校验记录，但没有隔离训练器的能力。

```python
from pathlib import Path
from paper2trial.bridge import run_bound

def observe(job, budget):
    run = train_and_validate(job, budget)
    return dict(
        status="ok", test_read=run.test_was_read,
        train_id=run.train_fingerprint, valid_id=run.valid_fingerprint,
        input=run.observable_contract, target=run.target_contract,
        seconds=run.training_seconds, metrics=run.metrics,
        unavailable=run.unavailable,
    )

report = run_bound(Path("runs/preflight"), Path("myproject"),
                   observe, max_jobs=2, lang="zh")
```

- 每次调用最多派发 `max_jobs` 项。每项开始前与返回后核对实现。成功写入 `records.jsonl` 的任务不会重复派发。每次返回更新 `review.html`、`review.json` 与 `reflection.json`。
- 将 `STOP` 文件放入实验目录后，当前调用会在下一个任务前停止。移除后可显式续跑。单写者标记为 `.writing`。异常中断残留时先核对进程与输出，再决定是否清理。
- 显式失败会中止本次派发并留下失败行。再次调用仅处理尚未记录的任务。未捕获的训练器异常会写入 `interruptions.jsonl` 再抛出，不会编造评估记录。崩溃发生在计算和落盘之间时，下次调用可能重跑该项。每个任务应有独立的幂等输出路径。
- 本地执行接口没有遥测或远程调度。它不管理 GPU 租约、检查点或数据存储。按项目规则单独绑定这些资源。对很大规模的矩阵，可以直接输出 `jobs.json` 交给已有调度器。


## Receiving an external batch

A remote trainer can be more efficient than one local process per job. Register the binding **before** submitting work. Hand the trusted runner the immutable program, its binding pin and the registered jobs. Its adapter must check the remote training protocol, split and input identities. It must return one JSONL object for each new terminal record. Include the original job fields, `binding` copied from the pre-run receipt, and the [actual observations](experiments.md). Keep execution failures with explicit reasons. Use an independent path per experiment.

```bash
paper2trial --lang zh ingest reports/bound incoming.jsonl --project my-project
```

The command holds a writer lock while validating the whole incoming batch. It rejects changed sources, a different binding, duplicate keys, test exposure and unpaired fields before replacing the local snapshot. Incomplete batches are fine. Send only new records. An empty batch can regenerate the derived views. The previous results stay intact if validation fails. Source checking reads shared files once per verification pass. Local hashing cannot prove what ran on another host. Keep the original job receipt and verify it independently.

For example, an AI analyst can read `review.json` and `reflection.json` in the bound folder, inspect the failed cases in each safeguard, and propose a new mechanism with a new receipt. Neither path dispatches experiments in response to recommendations.
