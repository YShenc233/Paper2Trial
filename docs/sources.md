# 来源与覆盖检查

## 数据源各自能证明什么

| 来源 | 能支持的判断 | 需要保留的疑点 |
|---|---|---|
| [DBLP 月度快照](https://dblp.org/xml/release/) | 计算机学科书目、来源、年份和 DOI | 会议流可能包含分卷、配套集和非研究内容。按书名规则过滤仍有遗漏 |
| [Paper Copilot](https://github.com/papercopilot/paperlists) | 会议标题、分轨、部分摘要、录用状态与代码字段 | 字段和覆盖年份因会议而异。主会、拒稿和撤稿要分开统计 |
| [OpenReview v2](https://docs.openreview.net/how-to-guides/data-retrieval-and-modification/how-to-get-all-submissions) | 指定公开 venue ID 的稿件记录 | 同一年不同分轨可使用不同 ID。限流或空结果不等同于无论文 |
| [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/tips-for-using-the-crossref-rest-api/) | 期刊 ISSN、出版年份、DOI、可用摘要 | 出版年与卷期年可能不同。出版社未提交摘要时保留仅有标题的记录 |
| [Papers with Code 归档](https://huggingface.co/datasets/pwc-archive/links-between-paper-and-code) | 历史作者代码和复现线索 | 归档时间有限。CC BY-SA 4.0 条款见数据卡 |
| [CodeOfPaper](https://huggingface.co/datasets/codeofpaper/paper-code-graph) | 论文与代码的候选边，区分作者和社区标注 | 标注可能由启发式规则产生。保留证据网址。数据卡标为 CC BY 4.0 |
| [GitHub 仓库 API](https://docs.github.com/en/rest/repos/repos#get-a-repository) | 检查时点的可访问性、分支提交和许可标签 | 未识别许可时检查具体文件、附带组件和数据许可。仓库链接无法证明论文已复现 |

使用 [DBLP 的元数据许可说明](https://dblp.org/faq/1474679.html) 和各数据源的原始条款。摘要、原文和软件可能有不同权利人。工具只发布实现，数据由使用者在本地取得。引用研究时回到原文和具体实现。档案中固定的快照不随在线源自动更新。

## 会议卷与收录边界

| 来源 | 读取范围 | 复核要点 |
|---|---|---|
| [ACL Anthology XML](https://github.com/acl-org/acl-anthology/tree/master/data/xml) | 2022 年起 ACL、EMNLP、NAACL、EACL、COLING 和 LREC 的主卷及长短文，保留已有摘要和 DOI | 2024 年联合会议在 COLING 下记一次。Findings、行业、演示和其他附卷另行处理。[ACL 2024 第三卷](https://dblp.org/db/conf/acl/acl2024-3.html)是系统演示，不能把所有编号卷算作主卷 |
| [Robotics: Science and Systems](https://roboticsproceedings.org/rss22/) | 2022 至 2026 年会议目录的题名及文章页 | 核对卷号。后续年份需先确认官方卷号及页面布局 |
| [PMLR](https://proceedings.mlr.press/) | 按目录中的会议年和精确系列名取论文集 | 已覆盖部分早年使用全名的 CPAL、L4DC、MLHC 和 AutoML。遇到同年多卷冲突先停下核实 |

```bash
paper2trial sync --years 2025 --anthology f4bd39e9feff2a0aa30af678b778c095b12f7ffa --venue ACL
paper2trial sync --years 2022:2026 --rss --venue RSS
paper2trial sync --years 2022:2026 --anthology
```

给定 40 位小写提交号后，程序直接请求对应卷，适合复查已知年份。未提供提交号时先锁定一次主分支版本，再查完整文件目录。网络限流、索引被截断、抓取或解析失败都会记入清单。按指定提交号请求不存在的卷会记录失败。旧快照可继续用于检索，汇报时请同时检查 `latest-sync.json` 和所用分区的下载凭据。要比较两个版本，请分别指定 `--home`，避免新版覆盖旧卷。同步后用研究的完整年份范围重新建索引。

每条正式卷记录只提供书目证据，状态为 `indexed`。合并时可能另有录用证据。题名或摘要中的仓库链接只用于后续核验，不能证明代码的作者身份、授权范围或可复现性。

## 选择范围

```bash
paper2trial scope
paper2trial sync --years 2025 --openreview ICLR.cc/2025/Conference
paper2trial sync --years 2024:2026 --crossref --venue TSG --venue "Applied Energy"
paper2trial index --years 2022:2026
```

来源名字由 [streams.py](../src/paper2trial/streams.py) 决定。自定义 JSON 的键是 `conf`、`journals`、`issn`、`copilot`，值是从来源流标识符到展示名称的字典。指定某个组时会替换整个组。例子如下。

```json
{"conf":{"kdd":"KDD","iclr":"ICLR"},"journals":{"tkde":"TKDE"},"issn":{"1949-3053":"TSG"},"copilot":{"iclr":"ICLR"}}
```

将配置放到全局选项 `--scope my-scope.json`。对一个研究项目使用独立的 `--home`。`--venue` 在同步时只限制 Paper Copilot 和 Crossref。DBLP 按快照下载，再于建库时按流过滤。OpenReview 只读取显式列出的 ID。

新增经人工核实的记录时使用 `index --add local.jsonl`。每行需有 `external`、`title`、`venue`、`year`、`status`、`link`，可附 `doi`、`abstract`、`keywords`、`code` 和 `detail`。本地维护者对状态证据负责。相同文件内的 external 必须唯一。

## 合并和检索

1. 每个来源分区保留校验值。下载校验失败时不提交部分文件。Crossref 页面的唯一 DOI 数须与源计数一致，必要时按互斥日期区间复查。若旧快照仍在，索引可以继续使用，必须同时检查最近一次同步是否成功。
2. 以规范化标题、来源名、年份和决定类别形成作品组，保留原始记录。相同题名而 DOI 不同的组列为疑点。跨年早期在线版本、题名变更和不同会议的扩展版本仍可能占多组。
3. 归档代码匹配限定在足够长、题名唯一、没有 DOI 冲突的已收录作品。摘要里提及某仓库只记为线索。双盲临时地址、框架依赖和第三方镜像均需核实。
4. 任务锚词用于直接匹配。领域信号和机制同时命中时可进入迁移通道。负面词扣分，排除词阻止进入候选。`components` 记录各项分值。没有使用星标、引用量或录用率作为科学价值的替代量。
5. 语义模式运行固定版本的 [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)，使用 ONNX 量化图、掩码均值池化、单位长度向量和最长 128 个词元。主要面向英文文献。按每篇论文最好的语义名次及词法名次做倒数排名融合，平滑常数为 60。为每个问题留出固定候选，避免对近义提问重复加分。
6. [BERTopic](https://maartengr.github.io/BERTopic/getting_started/embeddings/embeddings.html) 可使用预计算向量。默认使用 UMAP 和 HDBSCAN，未分配主题的文献保留为 −1。`bertopic-centroid` 以 MiniBatchKMeans 限定主题数。两种模型的主题编号没有跨次含义，主题份额受语料构成、检索范围和有无摘要影响。
7. `--code linked` 表示有仓库线索。`checked` 要求近 30 天内核验成功。`licensed` 再要求明确提交和已配置的 SPDX 标识。识别列表可以保守漏报。检查仓库实际授权、归属和允许的用途后再复用。

## 找不到代码时

```bash
paper2trial find-code --papers reports/round-01/direct/papers.json --limit 5 --out reports/leads
paper2trial --lang zh rank --task profiles/nilm.toml --code linked --out reports/after
paper2trial audit --papers reports/after/papers.json --limit 10 --out reports/checks
```

`find-code` 把少量已发表题名发往 GitHub，结果按搜索线索处理。`audit` 查询公开仓库元数据，没有下载或执行其内容。命中限额时保留已完成部分，稍后按需补查。缓存元数据会过期，重要决策前可加 `--refresh`。


## OpenAlex 补充摘要

在首次 `index` 后，用 `enrich --years 2022:2026 --venue KDD --limit 500`，也可用 `--papers reports/first/papers.json` 限定已有检索结果。给出两个限制时使用交集。仅处理公共源已有的单一 DOI，向 [OpenAlex](https://developers.openalex.org/) 发送最多 100 条一组的查询。配额由服务方决定。请求错误时已完成批次留在本地。已查询但无结果的 DOI 同样进入缓存，重复调用不会自动重查。检查摘要的使用条款，默认留在本机。

再次运行 `index` 才会读入这些补充记录。程序校验收据、DOI 和规范化标题，跳过原摘要已存在、题名不一致或身份不唯一的条目。标题变体可能造成漏配。摘要中的仓库链接仍需单独核验。重新生成受影响的向量、主题与审阅包。

## KDD 分轨

`kdd` 用会议目录逐条核对本地索引。2022 年取目录分段，2023 和 2024 年拉取研究与应用页面，2025 年增加数据集分轨，2026 年读取两轮名单。脚本内的数据按文本解析，不执行远端脚本。每年可用的分轨不同。`program.json` 保留来源、重复项和匹配状态。运行 `--program ... --track research` 时只接受该清单与本地索引仍然一致的工作。官方目录条数、唯一题目数、数据库匹配数和最终有摘要样本数要分开汇报。

只掌握录用论文时，可以分析公开工作的题材构成。计算投稿成功率还需要同口径的投稿分母和最终决定。用词频、主题份额或代码可得性推导投稿概率都会引入选择偏差。


## 同一书目流包含多个会议时

优先检查出版物名称。例如历史 BuildSys 卷出现在 SenSys 路径下时，按 BuildSys 收录并保留原始 DBLP 键。CHI 扩展摘要、SenSys 附属卷、ICCVW、ICDEW 和 WACVW 等会单列为 `secondary`。对已知的混合书目流使用保守匹配，可能漏掉新分卷名。查看单条 `detail` 和官方目录后再用于主会统计。升级索引后重新生成旧的分轨文件、主题向量和审阅包。
