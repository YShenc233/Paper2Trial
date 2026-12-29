# 来源、借鉴和选型

[功率区间与缺测检查](reading-audits.md)参考了[设备状态阈值研究](https://doi.org/10.1007/s11227-023-05149-8)中对标签构造的讨论。区间边界由用户指定，示例使用合成数值。缺失真值的配对误差范围由三角不等式直接推导。两项检查均独立编写，未引入第三方训练代码或数据。

[逐期选择代价检查](choice.md)参考了 [FFORMA](https://robjhyndman.com/papers/fforma.pdf) 对序列预测方法的选择与组合，以及 [Arbitrage of Forecasting Experts](https://web.cs.dal.ca/~ltorgo/publication/2019_ctpss19/2019_CTPSS19.pdf) 对时间顺序下专家表现的评估。工具直接核算既定选择的损失，没有引入这些项目的源码、训练器或模型。

[固定各类开机总量的排名检查](composition.md)使用[最优传输](https://arxiv.org/abs/1803.00567)中固定边际的基本约束。[按评价目标区分比例与代价的研究](https://proceedings.neurips.cc/paper_files/paper/2025/file/10c456d2160517581a234dfde15a7505-Paper-Conference.pdf)提示了报告两种变化的重要性。这里独立实现按组转移和最小持平预算，没有引入论文代码或求解器依赖。

[固定预算下的两组计划](quota-contrast.md)借鉴了[多种干预的 Qini 曲线研究](https://doi.org/10.1080/10618600.2024.2418820)对预算和分配收益的区分。这里直接比较同一批可配对验证记录上的两种名额分配，额外给出缺失收益的范围。公式与实现独立编写，没有运行原论文的估计器。

[首页](../README.md) · [数据覆盖与许可说明](sources.md) · [多 Agent 使用方法](team.md) · [运行依赖](../pyproject.toml)

Paper2Trial 用本地索引、研究者自己的训练入口和可复查的比较记录，把几类已有工具连接起来。以下逐项说明各自的作用。仓库没有附带论文全文、第三方数据快照、编码器权重或实验室训练数据。

## 实际使用的来源与组件

| 环节 | 上游 | 在这里的作用 |
|---|---|---|
| 论文发现 | [DBLP](https://dblp.org/xml/release/)、[Paper Copilot](https://github.com/papercopilot/paperlists)、[OpenReview](https://docs.openreview.net/)、[Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) | 读取书目信息、投稿与接收状态、来源和出版更新，保留冲突记录 |
| 分轨与补充 | [PMLR](https://proceedings.mlr.press/)、[ACL Anthology](https://github.com/acl-org/acl-anthology)、[RSS](https://roboticsproceedings.org/)、[OpenAlex](https://openalex.org/) | 部分会务目录、论文集、可用摘要与标识符。逐来源检查缺年、漏项和状态 |
| 软件线索 | [Papers with Code 历史关系](https://huggingface.co/datasets/pwc-archive/links-between-paper-and-code)、[CodeOfPaper](https://huggingface.co/datasets/codeofpaper/paper-code-graph)、[GitHub REST](https://docs.github.com/en/rest)、[Zenodo](https://developers.zenodo.org/) | 查找仓库和软件版本，区分链接、提及、作者实现、第三方复现与适配许可 |
| 基础索引 | [SQLite FTS5](https://sqlite.org/fts5.html)、[Requests](https://requests.readthedocs.io/)、[Apache Arrow](https://arrow.apache.org/docs/python/) | 本地全文检索、网络读取与可选的列式归档解析 |
| 语义检索 | [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)、[Tokenizers](https://huggingface.co/docs/tokenizers/)、[ONNX Runtime](https://onnxruntime.ai/) | 可选本地英文语义向量。与关键词检索通过[倒数排名融合](https://doi.org/10.1145/1571941.1572114)合并，保留原始名次 |
| 主题探索 | [BERTopic](https://github.com/MaartenGr/BERTopic)、[UMAP](https://umap-learn.readthedocs.io/)、[HDBSCAN](https://hdbscan.readthedocs.io/)、[scikit-learn](https://scikit-learn.org/) | 可选的跨年主题聚类与规模化近似。展示未分组论文、样本和年度分母。主题大小依赖来源和参数 |

从 OpenReview 收集文献再用 BERTopic 探索主题，是本项目的一个起点。主题代表内容相近的一组文章，不能由热度推断录用率。投稿、录用、期刊和不同会务分轨应在各自的分母下统计。

## 多 Agent 方案怎样选

当前版本采用一个协调者、三个独立角色和一个训练交接口。项目内有 [Codex 角色配置](../.codex/agents/)及与模型供应商无关的 [Python 调用接口](../src/paper2trial/team_live.py)。角色配置配合支持它们的宿主使用。宿主提供实际的任务分发、额度查询和队列接收。安装 Python 包后，离线阅读与证据复核可独立使用。

| 查阅的方案 | 适合的场景 | 本项目采用的部分 | 核对版本 |
|---|---|---|---|
| [Codex 子代理](https://learn.chatgpt.com/docs/agent-configuration/subagents) | 研究者在同一项目里同时查几个问题 | 项目内的独立角色，由协调者合并证据，单一位置提交训练 | [`f8cc658d`](https://github.com/openai/codex/tree/f8cc658d4616a071489aa0d2d67a04b57cb20412) |
| [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/multi_agent/) | 宿主控制工具调用、追踪和工作者 | 借鉴协调者保留最终判断的组织方式。无需安装 SDK | [`a5c9c903`](https://github.com/openai/openai-agents-python/tree/a5c9c90380becbdc8f5a882e08f911b6a845918f) |
| [LangGraph](https://docs.langchain.com/oss/python/langgraph/workflows-agents) | 多分支、持久状态、[人工中断与恢复](https://docs.langchain.com/oss/python/langgraph/interrupts) | 借鉴显式状态和暂停点。这里用本地计划及交接凭据，只执行一轮 | [`b7924123`](https://github.com/langchain-ai/langgraph/tree/b792412387b682fae4e5468f39e197d6bafccd52) |
| [CrewAI Flows](https://docs.crewai.com/en/concepts/flows) | 按角色分工和事件触发的流程 | 借鉴职责拆分。每份报告保留原文证据和异议，不引入额外运行时 | [`d5bde8b3`](https://github.com/crewAIInc/crewAI/tree/d5bde8b3e464faf44c47bf07a30d6aed84b31ff2) |

选择标准是人能随时接手、角色能各自找反例、重复提交能追查、训练能在 AI 停止后独立运行。这里只比较适配性，没有做跨供应商的性能排名。并行是否值得，按[同任务对照](team.md#怎么知道多人协作有没有用)测量。[有关多智能体扩展的研究](https://research.google/blog/towards-a-science-of-scaling-agent-systems-when-and-why-agent-systems-work/)也讨论了任务结构对效果的影响。

## 科研工作流参考

- [The AI Scientist](https://github.com/SakanaAI/AI-Scientist) 把选题、实验、成稿和评议串起来。本项目借鉴其中的评议环节，要求保留负结果和还没有核实的主张。
- [AI-Researcher](https://github.com/HKUDS/AI-Researcher) 讨论从论文检索到实现与实验的分工。本项目把论文出处、代码提交和本地适配分别留档。
- [autoresearch](https://github.com/karpathy/autoresearch) 展示固定训练预算下的小步迭代。本项目把控制变量和停止条件写进每轮比较，正式评测与探索分开。

以上三者仅作为流程设计参考。它们没有被打包进 Paper2Trial。任务配置、逐例对照、证据绑定、交接记录和离线报告见[本库源码](../src/paper2trial/)与[回归测试](../tests/)。

## 汇总标签

[Shukla 等的计数弱监督研究](https://proceedings.neurips.cc/paper_files/paper/2023/file/79a0c8e7ae8e403e39341ea6b0ba4c21-Paper-Conference.pdf)与 [LLP-Bench](https://arxiv.org/abs/2310.10096)提供问题背景和分组对照依据。[本库的计数示例](group-counts.md)独立实现固定分组、定长编码和组内共享校正，没有移植上游求解器。

## 许可边界

本库原创实现采用 [MIT](../LICENSE)。各来源保留原许可，索引里的链接不授予代码再发布权。收到一个仓库地址后仍需核对作者、论文对应关系、提交版本、许可证、依赖和数据条款。未确认复用条件时保留引用，按论文描述独立设计实验。不要把私有缓存或未公开的研究记录放进公共仓库。
