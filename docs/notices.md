# 复核出版更新

论文出现在会议录或期刊目录后，仍可能更正、撤回或恢复发表。核查的目标是帮助研究者决定哪些论文先回到出版方页面确认。仅凭 DOI 查不到更新，不能证明研究可靠。

## 准备快照

从 [Crossref 的说明页](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/)进入 [Retraction Watch 数据仓库](https://gitlab.com/crossref/retraction-watch-data)。取其中的 `retraction_watch.csv`，保留版本号和下载日期。应用读取本地文件，报告中记录文件的 SHA-256。跨日期比较时保留旧文件，每轮使用新目录。

```bash
paper2trial --lang zh notices --watch retraction_watch.csv --papers shortlist/papers.json --out results/check-01
paper2trial --lang zh notices --watch retraction_watch.csv --out results/catalog-01
```

第一条命令核对已有排名。第二条只读本地库里已录用、已索引或期刊状态的记录。若建库时用了 `--home`，在 `notices` 前传入相同目录。论文标识、题名、给出的 DOI 或可用状态与当前库不一致时，应重新生成检索结果。

## 查看并处理

打开 `notices.html` 查信号。`notices.json` 保留记录 ID、类型、日期、更新 DOI、数据源指纹和计数。按论文计数，每篇只有一种处理结果，同一篇可以有多条信号。

| 报告字段 | 如何解释 | 建议 |
|---|---|---|
| `hold` | 题名明确标撤稿、撤回，或原文 DOI 有撤稿记录 | 暂停作为正面依据，核对出版方声明 |
| `review` | 发现勘误、关注声明、恢复发表、更新通知、未知类别或多个 DOI | 区分原文和通知，查看版本，核对更正是否影响结论 |
| `no_match` | 可解析 DOI 在这份文件内未命中，题名也未触发规则 | 看看研究问题、方法和实际实验是否相符 |
| `no_doi` | 缺少可核对的 DOI，且没有题名信号 | 按题名、作者和官方会议信息另查 |

输入排名时还输出 `screened.json`。其 `items` 保留后两类候选及其原相对顺序和原字段，可供 `trace-code --papers` 使用。`no_doi` 给出其中仍缺标识的数量。程序不会删除索引记录、改写已有论文包或重排原始结果。已创建的审阅包若题名明确标撤回或撤稿，不能将该条设为 `adapt` 或 `reimplement`，可先 `defer` 或 `reject`。历史包若在更新前制作，请从最新索引重新核对。

## 误差来源

本地文件可能滞后。更新缺少原文 DOI 时仅计入 `register.unlinked`，不会用模糊题名猜作者身份。程序识别部分常见的英文题名前缀和后缀，其他语言、修订标题和来源间不一致仍会漏检。普通标题也可能看起来像更正通知。原文 ID 与更新 ID 用两个方向分别匹配，更新通知不自动算成已撤稿的原文。存在恢复发表记录时保留全部更新，交人工判断，不根据 CSV 行序决定最终状态。

在文稿和公开报告中注明资料来自 Retraction Watch，通过 Crossref 获取，并注明数据版本和核验日期。引用具体结论前请直接查证原文和发布的更新通知。
