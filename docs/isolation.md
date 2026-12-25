# 加速前，先核对进程和训练轨迹

研究中常把同一模型在同一进程里反复构建，或让多个进程在同一设备训练。要回答两个不同的问题。

1. 同一进程里创建的网络是否仍持有同一份可训练参数或缓冲区？
2. 固定训练数据、初始化与步数，独立进程并发跑时，能否重放串行轨迹？

## 检查两个独立构建的模型

仅在已经审阅、受信任的程序中调用。下面演示 Python 默认参数捕获可训练对象的情形。这里只在示例中使用 PyTorch，工具本身只依赖两个模型提供的接口。

```python
from paper2trial.aliases import compare_modules
from torch import nn

class Block(nn.Module):
    def __init__(self, activation=nn.PReLU()):
        super().__init__()
        self.activation = activation

print(compare_modules(Block(), Block())["shared"])
```

示例中的两个网络会共享 `activation.weight`。如果每个网络都应独立，使用 `activation=None`，在函数内部构造新对象。若一个网络内有意复用同一个可训练对象，修复时需要保留该网络内部的参数绑定。历史协议已经冻结时，先在独立进程复核和说明影响范围，避免直接改变网络结构。

检查只列出两个实例之间已注册的参数和缓冲区。`same_tensor` 表示同一对象，`shared_storage` 表示检测到同一设备上的同一起始存储地址，两个视图的元素可以没有交集。`opaque` 中的项无法完整检查。随机生成器、类属性、未注册列表和缓存还需单独检查。不要在下载的未审查仓库里自动导入模型。

## 回放实验

每组在同一设备上依次跑一次串行、若干并发、再一次串行。每个进程只训练一个实例。记录批次顺序、样本版本、精度、预热步数、计时步数、进程生命周期标识和各步结果摘要。可按下例在独立目录中生成一份合成数据，所有时间与指纹均为示意。

```python
from hashlib import sha256
from pathlib import Path
from paper2trial import isolation
from paper2trial.fetch import save_json

spec = dict(
    protocol="training-plan-v1", device="gpu-a", environment="fixed stack, fp32",
    data="same TRAIN minibatches", split="train", seed=1, warmup=4, steps=124,
    initial_scope="all model parameters and buffers",
    trace_scope="loss vector and last training output",
    cells=[dict(model="demo", window=512, width=2)],
)
plan = isolation.seal(spec)
isolation.export(plan, Path("frozen"))
pin = plan["pin"]
print(pin)

def example(label):
    return sha256(label.encode()).hexdigest()

rows = []
for phase, rank, begin, end in [
    ("before", 0, 0, 10), ("shared", 0, 12, 24),
    ("shared", 1, 13, 27), ("after", 0, 30, 40)
]:
    rows.append(dict(
        model="demo", window=512, phase=phase, rank=rank,
        process=f"run-{begin}", device="gpu-a", seed=1, warmup=4, steps=124,
        data_sha=example("data"), initial_sha=example("initial"),
        trace_sha=example("outputs"), final_sha=example("state"),
        start_ns=begin * 1_000_000, end_ns=end * 1_000_000,
    ))
save_json(Path("observed.json"), dict(plan=pin, sessions=rows, interference=[]))
```

将打印的指纹替换下方的 `PIN`。真实实验应在首次观测前独立留存原指纹。也可从 `spec` 对应的 JSON 文件用 `paper2trial isolation design.json --out frozen` 生成方案。

```sh
paper2trial --lang zh isolation frozen/plan.json --observations observed.json --pin PIN --out checked
```

在 `checked/isolation.html` 查看每组，在 `checked/isolation.json` 查失败原因及前后两次串行的逐项比较。示例两次串行各 10 毫秒，两路共用 15 毫秒，所以总吞吐为 1.333 倍。进程启动、预热、排队和读盘未计入。独占推理延迟需[另测](efficiency.md)。

- 所有区间使用同一主机单调时钟，左闭右开。同步设备后计时，所有并发进程须有非零公共重叠区间。`interference` 可加入已知的其他工作，每项含 `device`、`start_ns`、`end_ns`。同卡从首次串行到末次串行的整个区间留给该组。同一进程跨组或组内复用会标记所有涉及的组。
- `process` 推荐使用主机、启动时间和 PID 的组合。缺失的进程身份无法从并发槽号逆推。四类指纹建议固定字段名、顺序、形状、精度和字节序后对字节算 SHA-256。明确初态只覆盖探针还是全部参数，并说明数据摘要是否包含实际批次。
- 缺测、干扰、指纹不一致或进程复用会让倍数留空。命令成功只表示完成检查。自动化读取者应判断 `summary.complete == summary.planned` 并查看 `flags`。串行前后本身就有差异时，先排查随机算子和初态，记录误差量级。相同指纹只能说明所报范围一致，不能推出长期训练、泛化误差或完整队列耗时一致。

## Replay and process isolation

Run the Python example above in an empty directory. Use the printed pin with the CLI command and omit `--lang zh` for English. The synthetic example yields 2 × 10 / 15 = 1.333×. Each cell has one serial run on either side of a concurrent group. Timing uses the mean of the two serial durations divided by the concurrent makespan and multiplied by the worker count. The shared span includes uneven start and finish times. Only steps after warm-up count toward this ratio.

Use distinct process lifetimes across the whole design. Run all steps on one host clock and synchronize the accelerator at both boundaries. Capture other work as `interference` intervals with `device`, `start_ns` and `end_ns`. Use SHA-256 over a documented canonical byte format for data, initial state, traces and final model state. Disclose any partial probes. The checker cannot attest worker identity, input order or the absence of unreported work. A reused process, clock overlap with another experiment, missing slot, lack of shared overlap or a mismatched digest withholds the ratio. Examine the flags, including serial-to-serial drift, before attributing any change to concurrency.

The optional `compare_modules` helper compares two live, independently constructed PyTorch-like models. It examines registered parameters and buffers only. Storage matches can involve disjoint views. Opaque tensors and unregistered attributes need manual review. Use only trusted local constructors. A mutable module in a Python default argument can carry learned state across instances. Preserve any intentional parameter tying *within* one model when choosing a remedy.
