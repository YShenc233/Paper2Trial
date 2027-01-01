<div align="center">

<img src="docs/assets/overview.svg" alt="Paper2Trial · 合成功率示例。实测峰值为 70 瓦，原模型报 60 瓦，候选只报 20 瓦" width="100%">

**从论文到可检验的实验**

[English](docs/english.md)　·　[数据来源](docs/sources.md)　·　[实验协议](docs/experiments.md)　·　[多 Agent 协作](docs/team.md)　·　[致谢与选型](docs/credits.md)

<sub>Python 3.11+　 /　 SQLite FTS5　 /　 MIT　 /　 中文与英文报告</sub>

</div>

## Paper2Trial

Paper2Trial 帮你从论文中找到可用代码，设计公平对照，把结论追溯到原始证据。它适合已有训练项目、想让 AI 分担调研、又希望随时能接手的研究者。论文索引、实验记录和离线报告都保存在本地。

| 01　找论文和代码 | 02　找能推翻想法的证据 | 03　接入自己的实验 |
|:---|:---|:---|
| 按问题做关键词与语义检索，查看主题变化，追踪作者实现、版本和许可。 | 并行调查多个方向。每条路线先说清测什么、能用哪些信息、什么结果会让你改变判断。 | 保留训练入口，配对样本和预算，分开探索与确认，记录失败和未完成的比较。 |
| [文献库](docs/sources.md) · [源码核查](docs/trace.md) | [三方评议](docs/team.md) · [自动领票](docs/tickets.md) · [交接](docs/handoff.md) | [训练接口](docs/bridge.md) · [查回原文](docs/lineage.md) |

**让多条研究线一起推进。** [执行、测试和审查分别领票](docs/tickets.md)，每人只读手上这张卡需要的证据。[按当前空位分工](docs/tickets.md#先看能分出去多少工作)，待上游审完的票不会算进可领数。用[交接记录](docs/tickets.md#找出交接在哪一步等得久)查看待测试、待审查的数量与等待时间。返工时可以[只领指定票，或把未完成的工作归还原阶段](docs/tickets.md#返工时只领指定票)。测试结果跟随具体版本。改过代码就要重新验证。某个模块是否有效，可以在[实验前指定必须通过的消融](docs/experiments.md#验证模块是否有效)。

### 两分钟看懂一个反例

只看家庭总表，估计冰箱用了多少电。图中八个时间段长度相同。候选模型的平均误差最低，但它找回的冰箱用电量连原来的一半都不到。

| 合成示例 | 平均错多少瓦 ↓ | 同一时刻找回了多少真实用电 ↑ |
|---|---:|---:|
| 原模型 | 14.375 W | **85%** |
| 总是报零 | 12.500 W | 0% |
| 候选 | **8.750 W** | 30% |

如果目标是还原设备工作时段，先检查漏报。如果目标是降低功率误差，就保留这项改善并注明代价。[八个读数](examples/team.json) · [三份评议](examples/team-replies.json) · [分别看不同目标](docs/tradeoffs.md)

**同样的开机总量，换一家开得更多，谁会赢？** 在[两个家庭的合成示例](docs/composition.md)中，候选平均少错 0.95 W。让两户开机比例一样，优势只剩 0.25 W。调换两户的开机比例后，候选反而多错 0.45 W。工具会给出达到平局所需的最小改动，连同每户的具体比例。

**两次都选对四个中的三个，为什么一次亏、一次赚？** [错选代价检查](docs/choice.md)先锁定每个对象的选择，再看各期的实际损失。合成示例只改了一次错误的代价，每个对象的平均收益就从 −1 变为 +0.75。表中还会给出只比较共同对象、删掉任一对象和在组内随机分派时的结果。

**漏了几条读数，模型还赢吗？** [先查标签和缺测](docs/reading-audits.md)。两个时刻的功率分别为 0 W 和 160 W，都在 40–120 W 区间外，平均后却算命中。工具逐户列出标签翻转和覆盖率，还能算出缺失读数对模型胜负的最大影响。

**每分钟少错 3 瓦，整段电量反而更差？** [按时间长短核对电量误差](docs/energy-scale.md)。同一批读数逐格比较、两分钟比较和四分钟比较，结果可能不同。工具保留尾段，遇缺口分开算，分清正负抵消和真实改善。

**两套流程都平均错 9，模型真的一样好吗？** [把训练和评估分开核对](docs/replay.md)。两个合成站点使用模拟记录训练时，模型平均多错 1。再用模拟记录评估，误差却被低估了 1。工具能检查同一模型、同一组目标和两种输入是否逐一对应，并标出切换评估输入后排名反转的站点。

### 本地运行

需要 Python 3.11 以上和支持 FTS5 的 SQLite。在仓库根目录执行。两个示例都用合成数据，安装后可离线运行，无需模型账户。每次使用新的输出目录。

```bash
python -m pip install -e .
python -m paper2trial --lang zh demo --out reports/demo
python -m paper2trial --lang zh team examples/team.json --cards examples/team-replies.json --out reports/team
```

打开 `reports/demo/review.html` 和 `reports/team/team.html`。前者展示成对比较，后者解释图中的反例。程序可以读取同目录中的 JSON。第二个示例会重放已提供的答复，实际分发需接入[经过授权的宿主](docs/team.md)。

### 从自己的任务开始

如果新家庭第一周能提供冰箱的读数，之后只用家庭总表，要把它与从未见过这户分表的任务分开比较。仓库内有[负荷分解](profiles/nilm.toml)和[少标注迁移](profiles/adaptation-followup.toml)的任务示例。

```bash
paper2trial sync --years 2025 --paperlists --venue ICLR
paper2trial index --years 2025
paper2trial --lang zh rank --task profiles/nilm.toml --out reports/first
```

首次同步会联网读取公开目录。更新索引时写全要保留的年份与额外来源。排名用于安排阅读次序。覆盖面、正式录用状态、源码归属和许可还需分别核对。

> **让调研走在训练前面。** GPU 运行已接收的任务时，独立准备下一批论文、对照和停止条件。只有训练系统确认接收才计入可独立运行的队列。额度触及保留线时停下 AI，保留已接收的任务。[研究者接手](docs/agent.md) · [交接与排期](docs/queue.md) · [核对未来三天的训练储备](docs/reserve.md) · [独占效率复核](docs/efficiency.md)
>
> **磁盘空间也决定还能跑多久。** [按调度器的两个容量门槛复算](docs/reserve.md#磁盘空间不够时三天的任务能跑多久)，分开看已经排好的实验量，以及当前容量允许接续的时长。

> **两台机器同时跑，什么时候该补任务？** [按最早空出的机器安排调研](docs/fleet.md)。一台能跑 80 小时，另一台能跑 70 小时，想覆盖三天还差 2 小时。工具会检查重复派单、过期心跳和磁盘余量。

## 按问题查文档

<details>
<summary><strong>查一项结果、一个风险或一份报告</strong></summary>

| 要回答的问题 | 对应产物 |
|---|---|
| 只能拿到每组中有几个时间点处于开机状态，还能训练什么？ | [分组计数与受限校准](docs/group-counts.md)，逐字节比较时间、分数和随机分组，单列下发分组信息的成本 |
| 哪些论文真正进入了实验？ | [论文与实验双向检索](docs/lineage.md)，核对审阅版本、候选和对照，按原分母重算验证记录 |
| 别家交来的训练数据，在预测时已经到手了吗？ | [共享模型的时间检查](docs/chronology.md)按实际到账时间列出每个对象可用和应排除的数据。跨户训练前先核对这份清单。 |
| 越看重开机误差，排名会变吗？少一户还成立吗？ | [代价变化与逐组复核](docs/cost-window.md)，算出平均领先的完整范围，找出让结论反转的家庭 |
| 交票时怎样发现文件还没写完？ | [本机文件核验](docs/tickets.md#把检查落到实际文件)会检查 Python 语法、JSON 重复键和三人收到的文件版本。无需导入待核对的程序 |
| 训练前能看出名额根本调不动吗？ | [用优先分检查分配空间](docs/quota-feasibility.md)，先看多少台设备的机会能变、最多能转移多少名额，再决定是否值得训练 |
| 优先给最难的设备加时，比抽签更准吗？ | [固定名额的两步回放](docs/quota-replay.md)，先保存能看到的优先分，再用同样名额核对均值、最差结果和缺失成本 |
| 缺一条记录会改变两套方案的排序吗？ | [比较两份同预算计划](docs/quota-contrast.md)，找出缺失记录需要带来多大变化才能打平，并查看每个单位对结论的贡献 |
| 只知道服务覆盖多少组，结论能翻转吗？ | [按组分配的收益范围](docs/allocation.md)，给出最坏、最好、随机均值、去一组和精确胜出计数 |
| 上次检查后有什么变化？ | [按稳定编号对比两份进度清单](docs/changes.md)，只复核变化及异常。正式评测不进入调研材料 |
| 哪些年份、期刊或分轨没有数据？ | `coverage.html` 与 `coverage.json` |
| 哪些工作直接解决我的问题？ | `direct/papers.html` |
| 只搜题名或只搜摘要会漏掉哪些候选？ | [固定文献集合，比较双路排名与差集](docs/blindspots.md)，保留两路并集 |
| 更新索引后，哪些文章值得重读？ | [对比两轮检索](docs/reading-changes.md)，优先查新入选、身份、摘要和仓库证据变化 |
| 总误差更低，真正出现事件时却更差？ | [检查不同事件占比](docs/prevalence.md)，查看优势在什么条件下翻转 |
| 采样率看起来够高，能取多少连续窗口？ | [检查缺口与时间段配额](docs/continuity.md)，区分切窗位置和数据不足 |
| 训练之前能否排除不可能达到的目标？ | [核对效果上限](docs/ceiling.md)，逐例检查改动限制、固定分母和空模型 |
| 哪些相邻领域有可迁移的机制？ | `candidates/papers.json`，含关键词、语义问题和来源 |
| 哪些仓库可访问且有可识别的许可证？ | `licensed/papers.html`，附默认分支提交和检查时间 |
| 仓库实现了这篇论文，还是仅仅引用了它？ | [反查提交、README 和源码路径](docs/trace.md)，分开处理线索、提及与同名 |
| 作者把代码存在 Zenodo，怎么找到版本？ | [按论文查软件 DOI 与文件清单](docs/deposits.md)，先离线核对查询，再区分总入口、具体版本与引用关系 |
| 同一仓库改名了，还要读几遍？ | [按论文、仓库和提交合并线索](docs/triage.md)，保留冲突、代码行评语和未扫描的链接 |
| 论文库增量更新，只想重查有变化的关联？ | 用 [trace-code --linked --plan-only](docs/linked.md) 预览，再按固定提交和文献身份复用核查 |
| 读过源码后，怎样交给 AI 设计实验？ | [将任务、提交、行号与出版核查一并交给评审](docs/handoff.md)，逐篇保留排除原因和待核对事项 |
| 提高并发后还能比推理速度吗？ | [独立计时与同卡重叠复核](docs/efficiency.md)将训练吞吐和模型实测分开，缺轮或发现资源冲突时保留空位 |
| 并发时训练轨迹是否改变？ | [进程隔离与复现检查](docs/isolation.md)识别实例间参数共享，并逐组核对前后串行与并发的轨迹指纹 |
| 哪些证据还缺原文或代码核验？ | `review/evidence.json` 与 `review/decisions.json` |
| 有哪些可迁移的主题？ | `topics.html` 可检索年度占比、分母和论文样例 |
| 快速子集是否漏掉设备更换或其他时期？ | [按时期核查抽样和建议名单](docs/eras.md)，离线 HTML 和 JSON |
| 被拒绝的训练配对中，哪些样本永远找不到搭档？ | [检查每轮机会与跨轮去重覆盖](docs/matching.md)，支持固定对称规则 |
| 每层有抽查下限，风险排序可能颠倒，有限标注怎么分？ | [整数分配与可复核的最坏情形](docs/ordinal.md) |
| 换模型、种子和窗长后，有多少验证样本反复使用？ | [逐组核算对象、坐标交集与复用次数](docs/reuse.md)，保留各次原判定 |
| 数据相同，每批看到的样本也一样吗？ | [比较分批、末批和分组比例](docs/exposure.md)，可核对每一轮是否漏样或重复 |
| 方法名不同，预测结果也不同吗？ | [对照样本和输出指纹](docs/identity.md)，核对同分、失效组件和评分冲突 |
| 相同干预在两种模型上效果反向吗？ | [四组配对比较](docs/interaction.md)，按任务与上层分组分别计数 |
| 标注总时长固定，长片段省几次操作？ | [比较可抽取范围、合并请求和漏标概率](docs/spans.md)，先封存日历抽样再读标签 |
| 标注多少整块才有机会学到开机？ | [给定抽样设计，计算两种状态的样本不足概率](docs/support.md) |
| 按短训保留两个候选会错过谁？ | [锁定早筛清单并复核单模型代价](docs/shortlist.md)，离线表格和 JSON |
| 短训练的排名可信吗？ | `stability.md` 与 `stability.json`，含并列处理和选错代价 |
| 方法真的更好吗？ | `review.html`、逐对结果和下一步核验建议 |

</details>

<details>
<summary><strong>建立多年度文献库，核对会议分轨和出版状态</strong></summary>

## 建立自己的论文库

先从一个来源开始。下面取 Paper Copilot 公开目录的单年 ICLR 文件，保留分轨与审稿状态。

```bash
paper2trial sync --years 2025 --paperlists --venue ICLR
paper2trial index --years 2025
paper2trial --lang zh rank --task profiles/nilm.toml --out reports/first
```

要扩展到多年的会议、期刊和代码关系，按需选择以下来源。DBLP 全量压缩文件超过 1 GB，解析和本地索引另需磁盘空间。首次同步包含多个大文件和分页请求。

```bash
python -m pip install -e ".[links,semantic,topics]"
paper2trial sync --years 2022:2026 --dblp 2026-12-01 --paperlists --pwc --codegraph
paper2trial sync --years 2022:2026 --crossref
paper2trial sync --years 2022:2026 --pmlr
paper2trial sync --years 2022:2026 --anthology --rss
paper2trial sync --years 2026 --programs
paper2trial index --years 2022:2026
paper2trial --lang zh coverage --years 2022:2026 --out reports/library
```

[PMLR 论文集](https://proceedings.mlr.press/)可单独用 `--pmlr --venue ICML` 更新。默认识别 ICML、AISTATS、UAI、COLT、ALT、AutoML、CoRL、CLeaR、ACML、L4DC、PGM、MLHC 和 CPAL。按目录中的开会年份精确匹配，排除同名 workshop。原始 BibTeX、卷号、元数据年份和文件摘要均可追溯。相同编号、相同字段的重复记录合并，字段冲突或记录截断时保留上一次成功快照。前言单列。找不到卷号只表明当前目录没有匹配项。

`--years` 两端都计入。日期是可复现的发布示例。更新时选一个[已发布的月度快照](https://dblp.org/xml/release/)，在可变源加 `--refresh`。每次 `index` 都要给出想保留的完整年份范围和全部 `--add` 路径。旧快照仍在本地，索引只采用目录中月份最新的 DBLP 文件。查看 `latest-sync.json` 中的失败项，再看覆盖表。索引条数与主会录用篇数可能不同。

用 `--anthology` 选取 ACL Anthology 主卷，用 `--rss` 选取 Robotics: Science and Systems 的正式目录。可用 `--venue ACL` 或 `--venue RSS` 单独更新。运行清单记录版本、未列出的年份和失败分区。详见[会议卷与收录边界](docs/sources.md#会议卷与收录边界)。

用 `--programs` 接入 2026 年的 16 份目录，包括 MobiCom 的录用表、ACML 和 IEEE Big Data 的分轨日程，以及 IROS、SmartGridComm、SIGGRAPH Asia 和 SDM 的出版登记。收录状态随来源区分。CoRL 和 ACM MM 的重复展示经核对只计一次。ICDM 只覆盖现场报告。在更新前保存旧索引，运行 `editions --prior previous.sqlite3 --out changes` 查找同题名的不同版本和移出的代码证据。详见[年度目录与论文版本](docs/editions.md)。

## 复核会议分轨，按需补全摘要

以 KDD 研究轨道为例。先核对 DBLP 目录，再用 DOI 定额查询缺失摘要。下面的 `enrich` 只发出公开来源已记录的 DOI。完成后重建索引和分轨清单，避免沿用旧匹配。使用自定义数据时要重复传入全部 `--add` 参数。

```bash
paper2trial enrich --years 2022:2026 --venue KDD --limit 500
paper2trial index --years 2022:2026
paper2trial kdd --years 2022:2026 --out reports/kdd
paper2trial --lang zh rank --task profiles/nilm.toml --program reports/kdd/program.json --track research --out reports/kdd-search
```

`program.md` 按年列出官方名单、去重数量和匹配数量。`rank`、`hybrid`、`topics` 均可按已核验的分轨筛选。其他会议仍需分别核对录用状态和来源覆盖。详见[来源限制](docs/sources.md)。

## 先核对出版更新

用本地 Retraction Watch 表核对原文 DOI 和题名。报告单列撤稿、勘误、关注声明、恢复发表及无 DOI 的范围。给出排名时，另存可继续检索代码的候选清单。详见 [复核出版更新](docs/notices.md)。

```bash
paper2trial --lang zh notices --watch retraction_watch.csv --papers shortlist/papers.json --out results/check-01
```

</details>

<details>
<summary><strong>按任务检索，补查代码与原文，保留已有审阅</strong></summary>

## 从任务到 AI 审阅

复制 [任务配置](profiles/nilm.toml)，写明推理输入、目标、不可见信息、近义词、风险词和允许迁移的机制。在 [检索配置](profiles/nilm-scout.toml) 中按独立科学问题列出查询。提供了另一个[传感器任务示例](profiles/sequence.toml)。

```bash
paper2trial --lang zh scout profiles/nilm-scout.toml --out reports/round-01
paper2trial embed --fetch-model --linked-only
paper2trial --lang zh scout profiles/nilm-scout.toml --semantic --audit --previous reports/round-01 --out reports/round-02
```

第一条命令运行离线证据整理。第二条下载固定版本的量化编码器，并只对有仓库线索的论文建向量索引。第三条按问题融合名次，检查有限数量的公开 GitHub 仓库并生成变更清单。首次审阅将未核实的许可证列为未知。仓库可读、作者身份、实现与论文一致、允许复用是四个独立判断。

```bash
paper2trial topics --years 2022:2026 --venue ICLR --require-abstract --limit 30000 --minimum 30 --out reports/topics
paper2trial check reports/round-02/review
```

默认主题建模采用本地 MiniLM、UMAP、HDBSCAN 与 BERTopic。可加 `--features lsa` 使用词频和降维，或加 `--engine bertopic-centroid` 做预设簇数的规模化探索。保留噪声、年度分母和实际样本数。`--minimum 30` 只控制密度聚类的最小簇规模。跨年度比较应在同一模型和可比来源集合内进行。

### 更新文献后重用审阅

```bash
paper2trial --lang zh carry reports/round-01/review reports/round-02/review --out reports/checked-02
paper2trial check reports/checked-02
```

先把上一轮完成的审阅与本轮新生成的空白审阅包对齐。任务、原文证据、仓库版本或许可变化会使相应条目退回待审。默认连检索近邻的变化也要复查。只在确认变化限于检索列表时加 `--allow-rank-changes`。过期的代码适配仍需复审。输出的 `changes.json` 逐篇解释处理原因，`review.html` 可离线搜索反例和消融，两个输入目录保持原样。实验前单独绑定新版本的代码。

</details>

<details>
<summary><strong>核对样本、接入训练、追踪反例与跨时段结果</strong></summary>

## 核对验证对象

用 `paper2trial --lang zh populations examples/populations.json --out reports/populations` 区分未见对象和同一对象的后续时段，检查实际支持区间、重叠、时间顺序与要求间距。报告同时给出案例数和去重对象数，无需模型分数。见[范围格式与反例](docs/populations.md)。

## 检查真实训练样本

```bash
paper2trial --lang zh sampling draw.csv --out reports/draw-audit
paper2trial --lang zh plateaus bins.csv --step 8 --duration 3600 --floor 50 --out reports/input-audit
```

相同的随机种子可能选中不同的样本。对比实际 ID 和权重，把按规则排除的行与仍合格却被替换的行分开计算。对于传感器时间序列，还可以定位时间在走、读数却没有变化的片段。[输入示例和检查方法](docs/quality.md)包含两个最小 CSV。命令仅做诊断，不会删改训练数据。

抽样池改变时，可以用 [`pair_sample`](docs/coupling.md) 保留尽可能多的合格时间点和原始批次位置，再把整组样本按时间重排，单独检查顺序的影响。需要 NumPy。

## 标签只能按组上报时

512 个二元状态等分成四组，组内开机点数各用一个字节。接收端可以校准旧模型的组内共享偏差。若还需逐点发送组号，总开销可能超过原来的位串。

运行 `python examples/group_counts.py`，用相同的合成数据比较三种分组的消息长度和新窗口误差。需要 NumPy。见[接口、计费边界和反例](docs/group-counts.md)。

## 从审阅到实验

```bash
paper2trial plan reports/demo/plan.json --out reports/registration
paper2trial --lang zh review reports/demo/plan.json reports/demo/records.jsonl --out reports/comparison
```

将 `jobs.json` 交给你自己的训练器，按[接口](docs/experiments.md)写出每次完整训练的记录。工具会拒绝测试集参与选型、重复条目、预算差异和没有解释的缺失值。候选只会收到复核、暂缓或未齐的结论。训练器需要自行保证实际划分和输入安全。

需要在现有 Python 项目中接入训练时，按[训练器接入指南](docs/bridge.md)用 `bind` 关联已核验的论文、方法、负对照和本地源码。`run_bound` 接收项目自己提供的训练函数，按有限批次运行，支持停止、续跑和失败留痕。

如果整体成绩可能掩盖关键群体的失败，可以在[实验计划](docs/experiments.md#保护关键群体)里要求同一批案例同时满足多个阈值。示例包含只用于诊断的静默预测器。即便它在平均误差上占优，也不能进入复核。

已有后台训练队列时，可用 `paper2trial ingest` 接收带登记指纹的新结果。整批检查配对、来源和已有记录后再写入。详见[远程结果接收](docs/bridge.md#receiving-an-external-batch)。

想知道主指标获胜和活动误差达标的究竟是不是同一批案例，可用 [tradeoffs](docs/tradeoffs.md) 展开逐例代价。报告保留原决定，并分开列出空模型、损失与证据不齐的案例。

### 让反例指导下一轮检索

如果负对照追平、样本重复或不同任务的收益相反，可用 [followup](docs/followup.md) 核对原始绑定，生成逐案差值、适配问题和新一轮论文与代码清单。原有实验结论保持不变。示例配置见[少标注迁移](profiles/adaptation-followup.toml)。

### 同一方法能否跨时间段复现

```bash
paper2trial --lang zh contrast policy.json early late --out reports/repeat
```

用[跨段对照](docs/contrast.md)固定终点、辅助指标和额外对照。分别看每个时期，最后取持续胜出的任务交集。它会识别只提高展示样本分数、全量预测没有改善的情况。针对时间边界模糊的任务，可复用[跨领域检索配置](profiles/boundary-scout.toml)寻找活动定位、信号分离和事件分割方面的对照。

</details>

## 上游与设计参考

文献侧接入 [Paper Copilot](https://github.com/papercopilot/paperlists)、[OpenReview](https://docs.openreview.net/)、[DBLP](https://dblp.org/) 等来源。可选用 [BERTopic](https://github.com/MaartenGr/BERTopic) 分析主题。本库提供 Codex 项目角色和宿主接口，工作流参考 The AI Scientist、AI-Researcher、autoresearch，也比较了 OpenAI Agents SDK、LangGraph 与 CrewAI。[完整来源、版本和借鉴范围](docs/credits.md)。

## 边界

- 工具没有内置定时任务。每次调用执行一轮有限工作。刷新同一数据目录时请避免并发写入。
- 网络调用只用于显式同步、核对会议目录、补公开摘要、下载编码器、搜索公开代码或核对仓库。`--github-token-env` 可选读取当前进程的 `GITHUB_TOKEN`。不要把凭据写进配置。
- 暂不自动执行论文仓库中的任何文件。人工或 AI 适配器必须说明预测时可见信息、实现差异、许可和负对照。
- [MIT](LICENSE) 适用于本项目的原创实现。第三方论文、元数据、模型及仓库各自保留原有条款。不要公开本地缓存、私有记录或匿名评审材料。

## 开发

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
ruff check src tests
```

测试使用离线合成样例，覆盖来源去重、分轨、分页、名次融合、许可证时效、错误回滚、重复试验、预算配对和泄露检查。语义单测需要 NumPy。
