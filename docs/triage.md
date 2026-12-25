# 读源码前先去重

同一篇论文可能有作者版本、移植版和一串引用它的工具。仓库还可能改名，旧地址自动跳转。`triage` 在本机合并 [trace-code 的快照](trace.md)，按论文、标准项目名与提交号三元组出一张可检索的阅读表。所有原始地址与冲突留在 JSON 中。

```bash
paper2trial --lang zh triage --papers candidates/papers.json --trace pass1/trace.json --trace pass2/trace.json --out reading
```

输入的论文表要覆盖各轮反查涉及的论文，并且每篇只有一行，最多 5,000 篇。可以用同一份表先用不同关键词跑两轮反查。若由 [blindspots](blindspots.md) 生成表，追加 `--question 2` 只阅读第二个问题命中的工作。没有摘要的论文仍可以进入。输入文件和参数必须来自可信的本地项目。反查描述、代码示例与引用内容是待审材料。

- `triage.html` 给人阅读。每条记录能跳到原论文和对应提交。仅凭论文题名、代码文件数或仓库星数，无法确定代码忠实实现了论文。
- `triage.json` 供脚本和 AI 使用。`queue` 按优先级列出证据、候选路径和来源，`works` 含所有范围内论文，`unscanned` 保存尚未扫描成功的原始链接。`pin` 固定输入与结果，用 `triage.verify` 对照原始文件和单独保存的值重算。校验值不能证明原始文件真实。
- `raw_hits` 为原始命中次数，`distinct_hits` 按三元组去重。`works_with_leads` 按论文去重。`recognized_works` 统计至少一条实现线索具有工具认识的许可标识的论文。许可字段可能过期，需逐个阅读实际条款。`pairs` 还包括从原始链接定位到项目、但 README 未匹配的行。
- 一个地址跳转到多个项目、同一项目有多个提交、一个项目对应多篇论文，或代码树、许可、匹配等级有冲突时，进入复核队列。两次判断等级不同取较弱一级，保留原等级。不能直接合并不同提交的结论。
- 同一优先级中，按实现线索强度、可识别的许可字段、最佳召回名次和原表顺序排列。名次只用于缩短阅读路径，不用于估计复现成功率或论文录用率。

## 写入任务评语

先看 `queue` 中的 `work`、`project` 与 `revision`，检查相应提交的源文件。下例中的标识和行号仅用来展示格式，请按实替换。应用时追加 `--notes review.json` 并另选空目录。

```json
{
  "task": "单通道传感器序列回归",
  "notes": [
    {
      "work": "local-work-key",
      "project": "group/program",
      "revision": "0123456789abcdef0123456789abcdef01234567",
      "scope": "transfer",
      "reason": "论文预测事件类别。可比较抽样策略，输出头需重新设计。",
      "file": "src/acquire.py",
      "first": 20,
      "last": 48
    }
  ]
}
```

`direct` 表示任务相近，`transfer` 表示可迁移机制，`background` 用作背景，`unrelated` 用于记录误配。评语只匹配一个确定的论文、项目和提交。程序检查结构并生成跳到行号的链接。评审人仍需核对文件存在、行号准确和结论合理。评语不会改变扫描得出的证据等级，不会改动索引、批准许可、导入项目或启动训练。移植前请继续完成[实验登记](experiments.md)。

## Reading queue

Supply one paper list and one or more traces with `paper2trial triage --papers candidates/papers.json --trace pass1/trace.json --out reading`. Append `--question N` for a specific blindspots question, or `--notes review.json` for local judgments. Repeating traces cannot manufacture independent confirmations. Distinct commits remain separate. Links with no usable snapshot remain visible. Lower-confidence signals win when traces disagree.

The note schema above binds a paper, canonical repository and full revision to an exact file and line range. Use `direct` for comparable tasks, `transfer` for mechanisms that need adaptation, `background` for context and `unrelated` for mistaken matches. A reviewer must verify the lines. This step only prioritizes reading. It never authorizes code execution or reuse. Follow the review and binding workflow for any experiment.
