# 让实验中的反例决定下一轮检索

假设一个选样方法在几个任务上降低了误差，换成更简单的消融对照后却选中了相同的样本。此时需要查两类工作。一类回答选样时如何减少重复，另一类检验训练时的权重是否解释了收益。`followup` 从锁定的记录生成这两个问题，在已建立的本地索引中检索论文和代码。原有的复核、暂缓、未齐判定保持不变。

## 运行一轮

准备好论文库，按[训练器接入指南](bridge.md)完成一个绑定计划。每个方法在每个案例的每个登记种子上都要有记录。示例用已注册的候选 `focused` 和项目自定义的 `selected` 字段。按你的方法名和路径替换它们。未记录样本指纹时去掉 `--trace selected`。

```bash
paper2trial --home data --lang zh followup runs/first profiles/adaptation-followup.toml \
  --project ./training-source --method focused --trace selected \
  --per-signal 6 --code linked --out reports/next
```

命令会重新核对原始代码文件、记录所属的绑定、配对、数据划分和预算。原程序已改动时，使用登记时的源码快照。传给 `--project` 的路径要保持原相对目录。不要改旧登记文件。缺失的实验和失败记录需要先处理和报告。它们不能静默退出分母。

| 先看什么 | 如何使用 |
|---|---|
| `followup.html` | 对照表按原指标的自然单位展示，中位差值大于零表示候选更好。核对符号、胜平负与未知。 |
| `followup.json` | 保留原判定、触发依据、每个案例的差值、方法角色、输入和检索摘要。 |
| `papers.html` 和 `papers.json` | 找到具体论文、代码出处、匹配的任务信号与触发原因。多个原因可以指向同一篇文章。 |
| `deferred.json` | 查看因任务信号不足、标题匹配弱、只有仓库搜索线索而暂缓的条目。 |
| `NEXT.md` 和 `review/` | 交给研究者或 AI。先读一项同任务工作和一个跨任务机制，标明反例、部署输入、实现位置和最便宜对照。 |

## 对照怎样计算

先在每个案例内部对完整配对的种子取均值，再计算候选相对每个对照在主指标上的有向差。MAE 用对照减候选，F1 用候选减对照。对案例等权取中位数。任意案例主指标缺失时，该额外对照的总体差值留空。用 `--trace` 提供每个方法独有的 64 位小写十六进制 SHA-256 字段，全部登记种子上的值都相同才计为该案例匹配。样本相同仍可因权重、损失或训练顺序不同而给出不同预测。

| 信号 | 触发条件和适合追问的问题 |
|---|---|
| `prior` | 始终检索直接相关工作，检查最近的更简单方法。 |
| `overlap` | 至少一个案例与其他方法的所选字段相同。名额是不是已用尽了全部候选？ |
| `negative`、`ablation` | 候选相对对应角色的中位差值不大于零。负对照或简化版保留了什么信息？ |
| `support` | 有记录显式写入 `supported=false`。哪些样本或任务无法更新？ |
| `variation` | 主指标在案例间同时有提升和退步。不同家庭、时期或传感器是否影响收益？ |
| `coverage`、`tradeoff`、`baseline`、`shortfall` | 原判定触发联合约束、次指标、简单基线、主指标的相关警示。 |
| `replication` | 进入复核。哪些未参与探索的环境足以否定当前结论？ |

这些事后比较只生成后续问题。它们没有为多次筛选校正，也不能证明因果关系。重复命中同一篇文章或完全相同的预测应合并计数。新假设必须另行登记，继续隔离测试集。

## 如何换方向

复制[任务描述](../profiles/adaptation.toml)和[检索配置](../profiles/adaptation-followup.toml)，把两个文件放在同一目录。在任务中写明可用观测、禁用信息、关键词与排除词。`observations` 从任务的 `signals` 里选出最能限定领域的短语。`[terms]` 按信号指定可查的方法。未提供词组的触发项保留在 `unmapped` 中。

每个信号取 1–16 篇，最终按论文去重。候选池和返回量有上限，检查 `ranking_cap_reached`，并单独查看来源覆盖报告。跨领域工作必须有相应的观测线索和足够的标题匹配。纯粹在 README 中引用论文不代表有对应实现。`--code any` 可用于寻找缺少代码的最近工作。`--code licensed` 依赖已核验的可识别许可元数据。默认不访问网络，显式设置 `--audit-limit 32` 可核对有限数量的 GitHub 公开仓库。需要提高请求额度时可选 `--github-token-env`。下载、执行或移植代码前仍要核查许可、引用与依赖。

## Follow-up from a completed comparison

Run the example above with `--lang en`. Replace the candidate, original source root and optional trace key with those used by your trainer. The command revalidates the entire binding before making post-hoc comparisons. Positive differences favor the candidate in the metric's own units. A trace match requires equality across every paired seed in the case. It only means that the chosen field is equal. Include an explicit `supported=false` flag to identify failed update support even when fallback inference succeeds.

Keep `followup.json` and the original results together. Audit deferred items and source coverage. The signal vocabulary is editable and locally ranked. The output is a bounded review queue, with no code execution, automatic retraining or changes to the registered decision. Repeated exposure to validation cases is a source of selection bias. Confirm a new claim separately.
