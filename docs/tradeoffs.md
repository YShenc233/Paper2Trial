# 获胜的案例中，有多少也满足其他要求？

建议先读 [review 的判定规则](experiments.md)。假设三个案例中有两个的功率误差降低，两个的活动期误差在容限内。两个集合可能只重合一例。只看两个总数容易错把不同案例的优势连起来。

## 使用

```bash
paper2trial --lang zh tradeoffs path/to/registration --pin PLAN_DIGEST --out reports/costs
```

目录需要包含 `plan.json` 和 `records.jsonl`。把 `PLAN_DIGEST` 换成在看到结果前留存的计划指纹。若使用 [bind](bridge.md) 的登记目录，还可以加 `--project ./training-source`，核验登记时的源码和记录中的绑定指纹。未提供目录时，`source_pin` 为 null。登记记录不证明训练器实际遵守了划分。

- 从 `tradeoffs.html` 查看每个方法的原判定、主指标改善、各类案例数及未达到的中位数要求。
- 点击 `cases.html` 核对具体损失、未知原因与对应案例。报告可离线打开，不访问外网。
- 给研究助手读取 `tradeoffs.json`。其中包含原规则、原决定、逐案均值与差值、缺项、失败、记录和输出指纹。保存计划与原始记录，指纹方便复算时比较，不能认证提交者。

## 读数

保持原计划、方向、预算、分组和种子。每个案例先在登记种子内取均值。主指标相对改善采用有利方向的差值除以对照绝对值，严格为正记一胜。分母为零时保留案例并标为不可比。任一必要训练缺失、停止或失败导致配对不齐。缺失记录不会缩小总数。

对主指标已胜出的案例，进一步看三类条件。

1. 检查 `tolerances` 的原单位容限和 `relative_tolerances` 的百分数容限。原审查在全组中位数上执行。诊断表在单个案例上显示同样界限。
2. 检查所有 `safeguards` 的绝对界限和相对变化限制。若同一个指标受多条规则约束，保留每一条理由，案例只算一次。
3. 当 `min_null_wins` 大于零时，要求同一个案例也严格胜过空模型。只记录空模型指标但没有设胜数要求时，保留差值作为参考。

`aligned` 表示三类适用条件都通过。`costly` 表示至少一项已知损失，即使另一项未知。`unresolved` 表示没有发现已知损失，但至少一项无法核对。三者之和严格等于原审查的主指标获胜数。若没有任何额外条件，逐例达标等于主指标获胜。单例不套用全组的最低胜数或最低中位改善。

这是一份事后诊断。一个案例有代价不意味着整组失败。通过全组规则也不保证每一个案例都适合部署。要把同一案例必须满足的要求纳入后续选型，先在新计划填写联合保护规则，再用独立验证数据。切勿用测试结果挑选界限或算法。

## English

Use the command above with `--lang en`, a saved plan digest and a fresh output directory. The input folder holds a plan and the original validation rows. Add `--project` to check a source-bound registration. This report preserves each original verdict. For each primary win, inspect the intersection of applicable metric tolerances, joint safeguards and required null wins. A known failure takes precedence over missing secondary evidence. Counts keep all cases, including unavailable outcomes. Medians and win counts stay group-level. Distinguish this retrospective diagnostic from a rule written before seeing outcomes.
