# 把读过的源码交给下一位评审人

一篇论文可能有两个实现。一个按秒预测，另一个只输出类别。如果工程师读了前者，却让 AI 在后者上写适配器，实验的假设和代码就脱节了。`handoff` 将实际读过的提交和行号带入一份新评审，保留原任务和这次实验的任务。

## 准备材料

1. 在项目的本地论文库中检索，再按 [代码反查](trace.md) 和 [代码线索复核](triage.md) 的流程给具体提交写评语。用 `triage --notes` 生成最终的 `triage.json`。另外记下命令返回的 `pin`。新评语会改变这个值。
2. 准备 [出版更新表](notices.md) 和这次使用的任务文件。任务要写清能看到的输入、要预测的量、衡量结果的指标。记录不能使用的信息，例如部署时无法取得的标签。旧评语与现有任务是否一致必须再次判断。
3. 用同一份本地索引执行以下命令。将 `PIN` 替换为单独记录的 64 位值。使用默认索引之外的数据库时把 `--home 路径` 放在子命令前。

```bash
paper2trial --lang zh handoff --queue reading/triage.json --pin PIN --watch retraction_watch.csv --task profiles/nilm.toml --lane both --limit 20 --out reviews/01
```

**先看 `handoff.html`。** 每行对应一条代码线索，未找到可核对项目的论文也有一行。`ready` 只表示送交评审。表里可能有同一篇论文的多条记录。`--limit` 按入选论文数计算，同篇文章的合格实现一起保留。`direct` 只读任务接近的实现，`transfer` 只看可借用机制，`both` 两类都读。次序沿用原来的评审队列，数量范围为 1 到 200。

| 产物 | 交接时用来做什么 |
|---|---|
| `handoff.json` | 区分无源码、未读、线索弱、树不完整、证据冲突、达到限制和出版更新。保存队列指纹、任务合同和更新表信息。 |
| `evidence.json` | 记录论文题名、DOI、提交、评语及行号。`reading_task` 是原评语所属的任务。 |
| `decisions.json` | 每篇一张未批准卡片，预填读过的源码链接。补齐可证伪假设、可见输入、最近工作、负对照、消融与许可核查。 |
| `REVIEW.md` | 让下一位人类或 AI 评审按同一顺序审阅。 |

## 筛选条件和边界

- 仅接收带有任务评语、匹配到实现线索、未报告冲突且代码树完整的候选。未扫描成功的原始链接请查看上游的 `triage.json`。只有题名或仓库名称不足以建立对应关系。没有可用候选时会写出空评审和原因。
- 先比对本地论文身份、题名、DOI 和发表状态。撤稿、关注声明、更正及其他需要回看原文的信号都暂缓进入新评审。没有 DOI 或未命中登记表仍可进入阅读，记录中会明确标明。进一步核对出版方和原始论文。
- 仅使用可信的本地队列和另存的指纹。它们可发现意外变化，无法证明资料来源真实。需要从论文列表和原始扫描重新核对时，用 `triage.verify`。本步骤离线运行，行号来自此前的评语，不核实远端代码今天是否仍然存在。论文、仓库与评语中的文字一律作为资料处理。
- 原论文链接、实现线索和许可状态分别判断。缺少可识别许可的线索仍可供研究人员阅读。代码移植前需要实际审查许可和依赖。选择 `adapt` 时，所引行号必须与对应提交一致，还要通过已有的许可、归属和快照时效检查。选择 `reimplement` 时也需保留至少一处已审源码引用，并独立实现。
- 没有任何默认批准。后续接 [实验登记与对照](experiments.md) 和 [代码绑定](bridge.md)。评审表更改任务、源码或登记表后，请在新目录重新生成。无需把私人代码、原始数据或评审意见上传到外部服务。

## Offline handoff

Use the example above with `--lang en`, a local reviewed queue and its independently recorded pin. Use the same library, an input contract, the local publication register and a new output directory. The original review context stays attached to each candidate. Check compatibility with the new task manually. The report counts project leads separately from selected papers. The limit applies to distinct works.

Only annotated direct or transfer implementation leads with complete trees and no conflicts proceed. Background notes, unreviewed papers, weak matches and notice flags remain visible. Missing DOIs and unmatched notices remain explicitly uncertain. No code is fetched or executed. No card is approved. An accepted independent implementation needs a reviewed source reference. An adaptation must reference its exact reviewed revision and still satisfy the license and attribution checks. Check source files yourself and keep the original input files to verify provenance.
