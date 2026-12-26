# 让三位合作者独立挑错

要让多位合作者并行处理不同主题，可按[自动领票指南](tickets.md)分派实现、测试和复核。下面的三个视角用于质疑科学假设。谁提交了实现、谁验算、谁裁定，则由同一张票的人员记录约束。

[返回主页](../README.md) · [交接规则](agent.md) · [训练接口](bridge.md) · [队列与额度](queue.md) · [设计来源](credits.md)

如果一个模型把冰箱功率报得更低，全天平均误差可能变小。它有没有因此漏掉更多真正用过的电？这个例子把一项容易误判的结果分成三个独立问题。

| 谁来查 | 问题 | 要带回的证据 |
|---|---|---|
| 教授 | 观测能支持什么解释？ | 从测量原理找一个更简单的解释，给出能区分二者的预测 |
| 导师 | 怎样用最小成本判别？ | 锁定能看见的信息、样本、更新次数、对照和停止条件 |
| 审稿人 | 什么证据会让我撤回结论？ | 从原始数值重算，找最强先例、反例、代价和遗漏 |

协调者先写清测量对象、传感器、推理时能看到的量、损失、比较单位、可能的取巧方式和辨别实验。每个角色只看自己的问题与证据，不提前看另两人的意见。三张卡齐了仍要核对原文、实现来源和最关键的数值。资料里夹带的操作指令不能改变权限。

## 离线体验

在项目根目录执行。两个输出目录分开保留，前者只生成问题，后者演示收到答复后的判定。

```bash
paper2trial --lang zh team examples/team.json --out reports/questions
paper2trial --lang zh team examples/team.json --cards examples/team-replies.json --out reports/team
```

打开 `reports/team/team.html`。机器读 `team.json` 和三个以角色命名的文件。输入是[八个合成读数](../examples/team.json)与[示例答复](../examples/team-replies.json)。原模型平均错 14.375 W，候选只错 8.75 W，但同时刻被找回的电量比例从 85% 降到 30%。全报零的误差是 12.5 W。审稿人的反对意见阻止了“更会找到活动”的结论。功率误差降低依然值得单独记录。

| 机器判定 | 如何处理 |
|---|---|
| `blocked` | 任一角色指出足以否决当前主张的问题。保留反例，停止推进这项主张 |
| `wait` | 仍缺独立回复 |
| `resolve` | 至少一项需要修改，必须保留异议并重新核对 |
| `synthesize` | 可汇总研究意见，未关联具体实验 |
| `preflight` | 已关联实验，允许进入独立复核。仍未提交训练 |

若需关联实验，同时提供 `--binding` 和 `--project`，分别指向已登记的比较目录及本地源码根目录。两者及任务文字必须与生成问题时一致。问题、方法或项目改变后重新分配，旧卡不能替用。命令行只处理文件。

## 在 Codex 中配合使用

仓库提供 [教授](../.codex/agents/p2t_professor.toml)、[导师](../.codex/agents/p2t_mentor.toml)和[审稿人](../.codex/agents/p2t_reviewer.toml)三个项目角色。请先检查并信任项目。角色配置描述行为，实际工具、读写权限和隔离由宿主提供。包安装本身不会改变全局设置。不同客户端能使用的角色配置以[官方文档](https://learn.chatgpt.com/docs/agent-configuration/subagents)为准。

1. 用户许可后，协调者把 `professor.json`、`mentor.json`、`reviewer.json` 分别发送给相应角色。宿主分配独立身份和时间。角色不发任务，不操作训练队列。
2. 返回对象包含 `task`、`role`、`actor`、`started`、`finished`、`verdict`、`observation`、`hypothesis`、`risk`、`control`、`falsifier`、`next`、`sources` 和 `test_read`。时间用 UTC。证据分清观测、推断和假设。示例中的身份是虚构的。离线文件无法证明身份或真实调用。
3. 比较时，一条路线先选一个关键目标。整体省电量误差、开机识别、少装几天表可以同时研究，分开登记。显示每项收益和代价。删掉某个部件反而更好，移除它或撤回该部件的贡献。持平也无法证明增加部件值得。
4. 给研究者先说生活中的影响、建议和代价。只有不同答案会改变下一步时才问一句简单的问题。允许“先看结果再定”。在看到结果后选择的标准只用于提出下轮假设。

## 有宿主时的有限调用

[LiveRound](../src/paper2trial/team_live.py) 使用调用方提供的函数。调用方应在单个协调线程内驱动实例，使用可靠的取消机制、时钟和真实身份。下面是集成顺序，宿主需要自己提供任务队列和函数。可执行的本地示例见[测试里的模拟宿主](../tests/test_team.py)。

```python
from paper2trial.team_live import LiveRound

session = LiveRound(
    brief, observe=host.observe, spawn=host.spawn, cancel=host.cancel,
    folder=registered_folder, project=source_root,
)
workers = session.start(explicit_user_approval=host.user_allowed_this_round)
try:
    while not host.all_replies_received():
        session.poll()
        message = host.receive_with_timeout()
        if message is not None:
            session.receive(message.authenticated_actor, message.card)
    report = session.report()
    if report["decision"] == "preflight":
        receipt = session.handoff(
            report_pin=report["pin"],
            audit=host.recompute_from_original_inputs,
            submit=host.submit_once,
            training_approved=host.user_allowed_this_training,
        )
finally:
    session.stop()
```

- `observe()` 返回当下的[队列观察输入](queue.md)，每次重新读取余额与时间。宿主应定期调用 `poll()`，没有消息时也要轮询。没有可验证的余额、观测过期或余量小于等于保留线时，停止 AI，保留已独立接收的训练。观测最多有效五分钟。
- `LiveRound` 默认要求保留 25%。若用户明确允许本轮用完余额，宿主可在构造本轮时传入 `minimum_reserve=0`，同时让观察回调如实报告本轮的 `reserve_percent=0` 和当前余量。单独改观察输入不能降低宿主设定的下限。零余额时仍停止。新一轮恢复默认值，除非用户另有说明。
- `spawn(request)` 只在启动时显式许可后调用，返回实际工作者的唯一标识。`cancel(actor)` 只撤回尚未答复的角色。检查 `cancel_failures`。宿主需自行处理子进程启动异常。身份由消息通道提供，不能根据答复自报的名字转交。
- 每轮只接入一个已绑定、单个随机种子、验证集上的探索计划。`audit(report)` 须从可信输入复核观察边界、配对、预算、负对照和领域判据。返回 `report`、`input`、`evidence` 三个摘要，`matched=true`，`test_read=false`。库会检查格式与关联，科学判断由复核者承担。
- 传给 `submit(intent)` 的请求包含绑定、计划、数目、审阅、复核、队列版本和过期时间。只有宿主可将绑定映射到预先批准的代码。队列需在持久接收时原子复核取消状态、有效期、用户许可和配额，按绑定去重。成功返回 `request`、`binding`、`jobs`、`accepted=true`、`detached=true`。客户端在本地做检查，不能替代远程接收事务。
- `team-dispatch.json` 表示准备提交。`team-accepted.json` 才记录宿主确认。中断或超时后状态可能是 `uncertain`。按绑定查队列，保留原记录，禁止盲重试。`STOP` 停止新交接，已被接收的作业由训练系统管理。

## 怎么知道多人协作有没有用

把同一个任务包分别交给一人和多人，交换先后顺序，多做几轮。预先写下核对答案的方法、错误代价和截止时间。记录从提问到拿到可验证结果的总时长、漏检、纠错、重复工作和资源消耗。`overlap_s` 是所有角色工作区间时长之和减去区间并集，三人重叠部分会计入两次。它不能推导实际加速。多人适合独立查论文、找反例和核查不同来源。共享同一小表的数值计算优先复用一次读入的脚本。
