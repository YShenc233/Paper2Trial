# 论文检索的盲点

同一句检索问题，加入摘要以后，哪些论文掉出了前 20 名？同一文献库还可能有些期刊从不提供摘要。`blindspots` 把这两种影响拆开看，保留每个问题、每种范围、每条路线的入选论文。

索引有更新时，保留两次完整的 `papers.json`，用 [reading-changes](reading-changes.md) 生成复读清单。

## 运行方法

使用已建立的本地索引。第一次使用语义模型需安装可选依赖并取得校验过的编码器。已安装模型时，从第二个命令开始即可。

```bash
python -m pip install -e ".[semantic]"
paper2trial embed --fetch-model --linked-only
paper2trial --lang zh blindspots --years 2022:2026 --venue ICLR \
  --prompt "Active learning for time series under an annotation budget" \
  --prompt "Robust regression after a sensor change" \
  --limit 20 --out reports/coverage-questions
```

也可以指定一份之前导出的阅读清单，或者拿已对齐的会议分轨单独检查。传入清单时会按作品标识和题名重查本地索引，不采信清单里替换的摘要、代码链接和发表状态。请在专用输出目录运行。

```bash
paper2trial blindspots --papers reports/first/papers.json \
  --prompt "Distribution shift across households" --out reports/reading-audit
paper2trial blindspots --program reports/kdd/program.json --track research \
  --prompt "Time series under coarse supervision" --out reports/kdd-audit
```

在未提供 `--papers` 时按索引筛选，包含正式录用、期刊和一般索引记录，跳过 DOI 冲突。未限制场所或年份时会遍历全库。在已有权重的条件下全程离线，按批补充本地向量缓存。全库可能占用较多时间和磁盘。每条检索语句独立排名，最多 256 个问题，每路取 1 至 250 条。每 32 个问题计算一组相似度，同一批文献向量供各组共享。对比新旧问题时保持前面完整的分组和问题顺序一致。覆盖更多问题会增大报告。核对代码的单次阅读清单上限仍是 5,000 篇。

## 先看交集，再看差异

- `overlap.html` 显示问题、实际文献数、每路保留数量、交并集与 Jaccard 系数。系数等于交集大小除以并集大小。没有可比较文献时保留空值。
- `papers.html` 逐问题列出排名。每一行都能区分两路共同命中、仅题名路命中、仅扩展路命中。未进前列的名次保持缺失。
- `papers.json` 的 `items` 保留所有列表的去重并集与每次入选理由。`comparisons` 保存每路的命中和相似度，供 AI 复核。按问题和路径核查每个方向，避免把文件里的先后次序理解为总排名。
- `all` 让全部候选参加。`observed` 保持只选带摘要的文献，在相同文献集合中重做两路排名。两张表的候选基数不同，不能将其交集差额全部归因于摘要内容。
- 默认比较题名与题名加摘要。没有摘要时，第二路也只读题名。`--include-keywords` 让第二路再纳入可用关键词。该选项同时改变两项信息，不能单独衡量摘要的作用。

两路都使用同一个固定版本的 MiniLM 及文本长度上限，后面的内容可能被截断。升降是表示和语义相似度的变化。它不能代替全文、受控实验、明确的相关性标注或真实录用率。

## 交给研究者和 AI

先看两个方向的差集。是否只有题名含任务名？摘要是否把问题具体化为预测、分类、分解或区间估计？不同假设能否在现有输入和标注下检验？再用 [仓库反查](trace.md) 排除同名项目和引用清单。不要因未聚类、没有代码链接、单路低排名或缺少摘要就写“没有先例”。

## Dual retrieval

Run `blindspots` on the local index or a verified reading list. Each question has two independent rankings over all eligible papers and a second pair restricted to records with abstracts. Query text stays local. The default extended view adds the abstract to the title. Add `--include-keywords` to test the full metadata path. Review the union in `papers.html`, not just the intersection. Missing ranks are censored at the chosen cutoff. The JSON includes all per-question ranks, a document digest, model revision and repository hints. Rank movement measures retrieval sensitivity and cannot determine novelty.
