# 下一轮先读哪些论文

同一个问题每周检索一次，反复看前二十篇很费时间。固定问题和检索方式，比较两次 [blindspots 的双路结果](blindspots.md)，优先读新入选、摘要有改动或代码线索更新的文章。遇到旧方法在新条件下失效，可以另外提出新问题，单独建立检索记录。

## 离线对比

保留第一轮的整个输出目录。索引更新后，在相同范围、使用原模型、相同顺序的问题、相同关键词设置和相同截断数再运行一次，写入另一个目录。两份输入均需是完整的 `blindspots` 报告。普通检索清单只有题名和标识，缺乏两路排名。

```bash
paper2trial --lang zh reading-changes reports/week1/papers.json reports/week2/papers.json --out reports/update
```

对比过程不访问网络，不加载向量模型。选择新的输出目录，不会修改两份快照。问题本身、目录路径和代码线索可能包含未公开信息，报告应先保留在本地。

| 文件 | 谁来用 | 读什么 |
|---|---|---|
| `reading-changes.html` | 负责人 | 从有变化的作品跳到论文，查看变化原因、问题编号和代码线索 |
| `to-review.json` | AI 或下一次阅读 | 每篇只列一次，包含作品标识、题名及来源报告指纹 |
| `reading-changes.json` | 复核程序 | 比较的两个输入指纹、模型、问题、详细排名差、作品身份和仓库证据变化 |

### 哪些进入复读清单

1. 先核对题名、年份、场所、链接或 DOI 是否改变。按作品 ID 对齐，同一论文换了 ID 时可能出现退出与进入各一次。先人工消歧，再引用或计数。
2. 录用或索引状态改变，仓库新增、消失、修订号、可用状态、来源关系、证据地址或许可证标识改变，摘要可用性改变，任一阅读文本指纹改变，均需复核。同一篇可有多个原因。刷新时间与评分浮动不单独触发复读。
3. 新进入任一问题、任一路线并首次出现在整个并集的论文进入清单。已在并集的论文只改变路线或名次，单独记录。退出前 k 名不能说明论文被撤稿，进入也不能说明刚发表。仅名次变化的数量请看 `rank_only`。
4. 新报告会对完整题名与摘要逐篇计算指纹，启用关键词时也包括关键词。旧报告缺指纹时 `unknown_text` 记录无法比较正文元数据的重合篇数。缺指纹时不能据此断言摘要没有修订。如果保留了旧索引，请分别重建两版检索并核对原排名。不要用今天的摘要代填两次。
5. 比较器核对两路名次、顺序、交并集、候选反向索引和摘要可用性。它不能从截断后的清单验证底层文献库完整，也无法保证两次使用一样的场所、年份或跟踪范围。把原检索命令与快照一起保存。更换问题、模型、关键词或 k 时，开启新序列。

## 研究交接

先看 [训练进度的变化](changes.md)，写下要推翻的解释，再检查本次复读清单是否提供能区分解释的对照。代码地址只是线索，仍需查明论文与仓库的关系、代码版本、具体实现位置、许可证与部署输入。清单不会运行外部代码或启动训练。AI 到达[保留线](queue.md)后停止检索，已经独立提交的作业按原协议继续。

## English

Compare two complete `blindspots` reports with identical ordered prompts, embedding model and revision, keyword policy and cutoff. The offline report separates changes in work identity, publication status, reading text and recorded repository evidence from movement between routes or ranks. Keep the retrieval scope and original commands with both snapshots. Changes in scope can look like changes in the literature. Missing per-work text fingerprints are counted under `unknown_text`. Entries and exits describe shortlists only. Review `to-review.json` against the latest index before proposing any transfer.
