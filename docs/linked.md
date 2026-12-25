# 复用以前核对过的仓库

适合论文库扩充后，先看需要重查哪些项目，再决定读取多少公开仓库。输入是当前索引、已筛查论文及可选的旧版 `trace.json`。适配器只读 GitHub 公开元数据、指定提交的 README 和文件树，不克隆或运行代码。

## 先做离线预览

```bash
paper2trial trace-code --linked --papers notices/screened.json --plan-only --out first-plan
paper2trial trace-code --linked --papers notices/screened.json --limit 30 --out first
paper2trial trace-code --linked --papers notices/screened.json --reuse first/trace.json --plan-only --out next-plan
paper2trial trace-code --linked --papers notices/screened.json --reuse first/trace.json --limit 30 --out next
```

- `--linked` 只访问本地索引解析出的关联。外部传入的论文列表不能覆盖题名、仓库或 DOI。`--plan-only` 不发送网络请求，生成 `project-plan.json`。
- `--reuse` 可以重复使用。优先保留符合条件且核查时间最近的固定提交。需要检查当前最新版时，省略历史记录即可。历史元数据只代表当时状态。
- `--limit` 每次限制新增访问的项目数，可取 1 到 500。旧版里未完成读取的项目会重新排队。短列表的未查项会优先于上次确认不可用的项目。结果中的 `complete`、`errors` 和 `reuse.deferred` 分别记录覆盖情况、请求错误和推迟项。已检查的根目录也可能是归档、缺失或空仓库。进程无报错不代表实现可用。
- 若需认证，在运行环境配置 `GITHUB_TOKEN` 并加 `--github-token-env`。不要把凭据放入报告、命令文本或仓库。

## 什么情况下必须重查

假设一篇论文指向项目 A。下次更新时，另一篇新收录的论文也指向 A。旧的代码快照没有核对新文献，A 会重新进入读取队列。论文标识、题名、链接、DOI 或可供匹配的项目关键词改变也会触发重查。上一轮未涉及的文献不会因继承旧报告再次被当作已检查。历史上只是被提及的其他文献，如果已离开本轮范围，就从继承的匹配中移出。

报告只覆盖索引指向的项目和复用范围内的匹配。若要检查全新论文是否在其他项目中被引用，需显式执行新的检索。每个沿用的项目都记录历史报告摘要与核对范围。使用自己留存的可信快照，摘要可以校验内容变化，无法证明他人提供的报告真实。

## 如何进入实验

先用[检索对照](blindspots.md)找出两个排名的分歧，再检查[出版版本](editions.md)和[代码证据](triage.md)。只把与机制、输入条件和对照匹配的条目交给人工审阅。论文排名、仓库元数据或代码出现次数都不能直接触发训练。
