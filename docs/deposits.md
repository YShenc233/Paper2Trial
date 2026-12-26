# GitHub 之外的软件归档

有些作者用带 DOI 的独立归档发布软件。先查公开文献的题名与论文 DOI，再查看具体版本的代码文件。这个步骤补充 [GitHub 核实](trace.md)，不改变论文排名。

## 先核对将要发出的查询

从 `papers.json` 中挑选 1 到 20 项，保存为含 `items` 的 JSON，保留每项的 `work`、`title` 和可用的 `doi`。沿用建库时的 `--home`。建议同时提供[出版通知清单](notices.md)。

```bash
paper2trial --lang zh deposits --papers selected.json --watch retraction_watch.csv --out plan
paper2trial --lang zh deposits --papers selected.json --watch retraction_watch.csv --online --inventory --out check
```

第一条命令只读本地库，在 `plan/deposits.json` 的 `plan.papers` 里预览查询。第二条命令向 [DataCite 公共接口](https://support.datacite.org/docs/how-do-i-query-the-rest-api-and-whats-in-the-response)发送库内公开题名的规范化短语及可解析的论文 DOI。选择 `--inventory` 还会向 [Zenodo](https://developers.zenodo.org/) 查询匹配到的具体版本编号。省略后仅查注册元数据。不要选择保密文稿或含私人材料的自建索引。命令不发送任务描述、提示词、摘要、实验数据、GitHub 令牌或本地路径。

每次使用新输出目录。若题名、DOI 或公开状态与本地库不一致，先重建筛选结果。题名过短且没有合适 DOI 时无法形成查询。多 DOI、明确撤回或带待复核通知的记录不会发送。缺 DOI 仍可查题名。漏检和出版风险见[出版通知](notices.md)。

## 怎样读结果

`deposits.html` 可筛选。`deposits.json` 保留查询、响应摘要值、匹配依据、版本关系、许可声明和可用文件的元数据。对同一次检索按软件 DOI 去重。以注册记录中的方向为准。

| 标签 | 能说明什么 | 接下来查什么 |
|---|---|---|
| `linked` | 注册者声明软件附属于该论文，或论文介绍该软件 | 查作者网页、具体版本和真正的实现入口 |
| `title` | 软件与论文同名，或有明确的实现类题名前缀 | 排查同名论文与独立复现 |
| `concept` | 指向版本集合的总入口 | 找到具体版本 DOI，避免再算一份代码 |
| `mention` | 软件仅引用该文或基于它派生 | 核对它实际实现的机制 |
| `ambiguous` | 同一记录元数据变化，或在本次名单内有多个直接匹配 | 分别核对来源，暂停自动采用 |

例如，[ACML 论文的作者页面](https://research.schlembach.be/publications/schlembach_tightening_2026/schlembach_tightening_2026.html)给出[代码 DOI](https://doi.org/10.5281/zenodo.23807278)。题名匹配会同时看到[版本总入口](https://doi.org/10.5281/zenodo.23807277)和具体版本。只能算一条具体版本线索。即使作者页面已经确认，工具仍保留它实际核对的题名证据，不替你补写作者判断。

每个查询最多取前 25 项。若超过上限，报告 `truncated`。每次最多核对 20 个 Zenodo 版本，剩余标成 `deferred`。读取失败单独计数，调用方可用非零退出码发现错误。无记录、未检查和查询失败都不能写成“没有开源代码”。软件归档里出现许可声明不代表全部文件和数据都允许复用。命令不读取文件内容，不跟随返回的任意下载链接，也不执行代码。开始实验前仍要检查源文件、许可范围、依赖与公平对照。
