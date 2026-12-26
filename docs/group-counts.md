# 分组计数能支持哪一类训练

假设一行有 512 个开关标签，每个标签一位。把这一行等分成四组，每组只交回 0 到 128 之间的开机点数，共用四个字节。研究问题是，在相同的四个字节下，怎样分组能让预测更可靠？

比较按时间、旧模型分数和预共享随机顺序分组。每种规则单独产生一条消息，用同一个更新器，再在新窗口上检验。若消息接收方必须先发送每个点的组号，每行还要 1,024 位。这时回传的四个字节不足以说明通信有优势。

## 先跑一个可检查的例子

在仓库根目录执行。示例只在内存里生成小型数据，输出 JSON。安装依赖后运行无需网络。

```bash
python -m pip install -e ".[sampling]"
python examples/group_counts.py
python -m pytest -q tests/test_group_counts.py
```

最后一条命令需要开发依赖 `.[dev]`。示例前 16 行用于校准，后 5 行用于评分。每个方案计数消息实际为 64 字节，逐点二元位串为 1,024 字节。若按分数分组的组号逐点另发，则另计 16,384 位。生成器不代表任何实际设备，示例分数不构成性能证据。

| 步骤 | 使用的输入 | 函数 |
| --- | --- | --- |
| 共同确定分组 | 已冻结的分数、规则、随机种子 | `group_indices` |
| 测量端按组计数 | 原始二元标签与索引 | `group_counts`、`pack_counts` |
| 接收方核验 | 整包字节与预先约定的形状 | `unpack_counts` |
| 训练端估计 | 逐点旧分数、聚合后的特征、解码计数 | `pool_features`、`fit_count_shift` |
| 新窗口预测 | 新的总信号和固定模型 | `restore_shift` |
| 独立核验 | 参数、训练端同一份输入 | `count_objective` |

[完整示例](../examples/group_counts.py)中 `meter`、`calibrate` 和 `predict` 的参数分开。不要把训练端的计数放进未来窗口的预测，也不要用标签排列组员。分组无法替代隐私机制。

## 为什么知道数量就能更新

对某一组内的点，保留固定的分数 $L_i$，组内共同加上一个校正量 $h = D^T θ$。这里 $D$ 是固定的组特征，$K$ 是正例数。逐点二元交叉熵的和为

$$
\sum_i \log(1 + \exp(L_i + h)) - K h - \sum_i y_i L_i.
$$

最后一项与参数无关，所以删除它仍能得到相同的梯度和最优参数。求解器在所有组上求和，再加正的二次惩罚 `ridge * ||theta||² / 2`。有惩罚时目标严格凸。返回的目标函数值已省略未知常数，不能将它与原始损失或另一套分组的目标值直接比较。应在共同且未参与拟合的样本上重新计算目标指标。

两个反例值得先查。

- 一组两点的标签可以是 `[1, 0]` 或 `[0, 1]`，计数相同。若允许两个点分别改变分数，两者会给出不同方向的梯度。因此不能恢复自由逐点训练。
- 组内旧分数即使平均值相同，每点经过 sigmoid 后再加总仍可不同。`pool_features` 保留每个旧分数，只平均用于计算校正量的特征。

[计数弱监督](https://proceedings.neurips.cc/paper_files/paper/2023/file/79a0c8e7ae8e403e39341ea6b0ba4c21-Paper-Conference.pdf)已有更一般的计数似然研究。[LLP-Bench](https://arxiv.org/abs/2310.10096)专门区分按特征和随机构成的组。这里实现特定的共享校正，对照不同分组并核算字节。没有移植两篇工作的源码。

## API and wire format

The two modules require NumPy. Import [group_messages](../src/paper2trial/group_messages.py) and [count_calibration](../src/paper2trial/count_calibration.py) directly. The base package keeps its optional imports lazy.

- Offsets have shape `[B, T]`. Equal-size groups require `T = G × S`. The index array is an int64 permutation of time coordinates for each row, reshaped to `[B, G, S]`. Empty rows, missing or repeated positions, and nonbinary labels are rejected. Score ties follow the seeded shuffle order. Record both the NumPy version and the exact ordering convention if two devices must interoperate.
- `pool_features` takes offsets, numeric features `[B, T, P]` and indices. It returns grouped offsets `[B, G, S]` and fixed group means `[B, G, P]` as float64. Add an explicit column of ones if a bias is needed. Both arrays are required for fitting. The label input is the integer count matrix `[B, G]`.
- `fit_count_shift` returns a frozen `CountFit`. Its `residual` is the maximum absolute gradient component. Invalid inputs, nonfinite arithmetic or missed convergence raise exceptions. Keep failures in the denominator. Tune any regularization only on training data.
- Wire order is row-major, most significant bit first, using `S.bit_length()` bits per count. Right-pad only the end of the complete message with zero bits. With group size three, counts `[0, 1, 2, 3]` produce byte `0x1b`. Omitting the last field gives `0x18`. The decoder checks the length, zero padding and range. The shape is supplied out of band. This format has no version header, authentication or error correction.
- Compare a fixed maximum size with a fixed maximum size, and a mean cost with a mean cost. Include all-zero windows, dropped replies, synchronization, codebook or model transfers, and a sparse lossless alternative when applicable. Identical counts do not imply identical label positions or individual privacy.

[回到首页](../README.md) · [回归用例](../tests/test_group_counts.py)
