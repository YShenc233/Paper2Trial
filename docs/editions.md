# 年度目录与论文版本

想区分会议新论文、期刊成果展示和代码线索，先检查同一来源的列表，再比较两次建库的变化。三类计数代表不同问题。

| 单位 | 用法 | 局限 |
|---|---|---|
| 原始条目 | 目录行、论文编号、来源与页面摘要值都保留在本地 | 可能包括重复提交、不同题名或分会场 |
| 公开记录 | 每个场所、年份和公开类别内用规范化题名聚合 | 同题名不一定是同一成果，跨场所也可能是同一篇 |
| 代码证据 | 沿用具体关系、来源和仓库 | 题名配对不能证明作者身份、许可或复现成功 |

## 复查目录

```bash
paper2trial sync --years 2026 --programs
paper2trial sync --years 2026 --programs --venue CoRL --venue ICDM
paper2trial index --years 2022:2026
paper2trial --lang zh coverage --years 2022:2026 --out coverage
```

若只更新一个来源，在同步命令后加 `--venue RecSys`。更新已有页面用 `--refresh`。建库时提供希望保留的完整年限、书目范围与自备清单。同步一年的目录不会自行缩小索引范围，重建索引时省略的来源会退出索引。

* [ICASSP 2026](https://cmsworkshops.com/ICASSP2026/papers/accepted_papers.php) 的 4,589 行有 4,588 个规范化题名。有一组相同题名对应两个不同编号。保留编号及目录链接。`accepted` 表示官方录用名单中的条目。[展示规则](https://2026.ieeeicassp.org/publishing-and-paper-presentation-options/)允许已发表期刊论文到会展示。不能据此推断每条都有新的会议出版物。
* [BMVC 2026](https://bmvc2026.bmva.org/proceedings/) 的 405 个编号分别核对论文页面。来自这两个来源的题名记录没有增补虚构摘要。在需要摘要的分析中明确检查覆盖率。
* [RecSys 2026](https://recsys.acm.org/recsys26/contributions/) 的 263 行保留全部九类标签。65 行长文与 29 行短文合并为 92 个研究 DOI，其他 169 行进入 `secondary`。有三个 DOI 重复出现，其中一个使用两个题名。按[出版方登记](https://api.crossref.org/works/10.1145/3773078.3831839)统一该条记录的词语和数学符号。快照保留两个原题名。

* [CoRL 2026 录用页](https://2026.corl.org/program/accepted-papers)列有 687 张海报。每一场口头或重点报告都须与海报在 OpenReview 编号、题名、海报场次、展位和报告场次上相符。合并后 594 篇仅有海报，21 篇兼有口头报告，72 篇兼有重点报告。687 篇记为 `accepted`。程序只解析内嵌的静态名单。页面外壳可能变化，核对时分别记录页面摘要和提取出的条目。
* [ICDM 2026 现场日程](https://icdm2026.neu.edu.cn/DetailedSessions/list.htm)列出 34 场、324 篇。研究轨长文 127 篇、短文 114 篇，应用轨长文 41 篇、短文 42 篇。按论文编号核对页面锚点与显示标签，保留分轨和长短标记。全部记为 `indexed`，不能由此推算大会录用总量或录用率。
* [ICSE 2026 研究轨](https://conf.researchr.org/track/icse-2026/icse-2026-research-track)只读取录用表格。321 个条目与[会方统计](https://icse2026.hotcrp.com/)一致。日程内的重复条目不进入计数。研究轨以外的期刊展示、工作坊分别核查。
* [AutoML 2026](https://2026.automl.cc/accepted-papers/)录用页中的 ABCD 10 篇与 Methods 15 篇进入 `accepted`。两个轨道可能共用同一个投稿数字，因此同时保留轨道和 OpenReview 标识。排除 14 个晚期摘要和 5 场已发表工作展示。
* [ACM MM 2026](https://2026.acmmm.org/site/technical-programme.html)主轨的 162 场口头报告都有相同编号、标题和摘要的海报。合并后有 1,703 篇，其中 1,701 篇带摘要，全部记为 `indexed`。同时保留两种展示的标志。适配器只保留书目信息和摘要，舍弃原始日程中列出的作者邮箱。
* [CIKM 2026 日程](https://cikm2026.diag.uniroma1.it/cikm-program/CIKM2026_program.html)中，596 篇长文、234 篇短文和 86 篇应用研究记为 `indexed`。45 篇资源和 44 篇演示记为 `secondary`。1,005 个 DOI 分别核对，从给定链接中提取标识后重建出版方入口。

日程能说明会上列出了哪些论文。只有录用记录和投稿总数的口径都匹配时，才可以谈对应的录用率。新出现的同名论文还需核对作者、版本或出版说明。

适配器只请求固定的官方 HTTPS 地址，不下载论文或执行外链代码。条目数、分轨、论文编号和下载长度通过检查后才更新本地分区。网页改变时先复核结构和总数。`not-listed` 表示适配器尚未支持这个组合。

## 比较两次索引

在刷新前用 SQLite 备份 API 保存独立副本。示例使用显式工作目录。

```bash
python -c "import sqlite3 as s,pathlib as p; a=s.connect(p.Path('catalog/library.sqlite3').resolve().as_uri()+'?mode=ro',uri=True); b=p.Path('previous.sqlite3'); b.touch(exist_ok=False); a.backup(s.connect(b))"
paper2trial --home catalog sync --years 2026 --programs --refresh
paper2trial --home catalog index --years 2022:2026
paper2trial --home catalog --lang zh editions --prior previous.sqlite3 --out change-review
```

首次使用时先建立初始索引。比较命令只读两个数据库。`editions.html` 用于人工复核。`editions.json` 保留两边分区指纹、公开记录与关系计数、同题名版本、移出的逐条代码证据和报告摘要值。报告摘要值覆盖报告本身，不替代数据库文件校验。只显示涉及新增记录的题名组，不能找出所有改题、翻译或实质重复。沿用相同输入范围更易解释差异。

对照时依次核对 DOI、论文版本说明、作者、数据划分和仓库指向。撤下旧关系可能源于题名失去唯一性、范围改变或新的来源证据。继续存在的其他证据另列。没有证据表明仓库被删除时，保留待核查状态。
