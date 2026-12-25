# 同一批样本，优化器看见了什么？

用固定批大小训练时，调换样本可能改变最后几步的组成。即使所有样本恰好出现一次，短批的均值仍会改变每个样本对平均批损失的贡献。先从数据加载器实际返回的顺序生成记录，再用 `exposure` 比较。

## 两份输入

`pool.csv` 的每一行对应一个训练样本。`sample` 在整个表内唯一。`group` 可以是站点、设备或训练侧已知的类别，建议先去标识化。`value` 是一个有限的样本统计量，`activity` 是零到一之间的活动比例。所有行必须来自 TRAIN。

```csv
split,sample,group,value,activity
train,a,A,0,0
train,b,A,2,0
train,c,A,4,0
train,d,B,6,0
train,e,B,8,1
```

`order.csv` 保存优化器看到的样本顺序。不要重新按编号排序。同一方案的所有轮次连续排列，轮号从 1 开始，每轮完整遍历总体一次。

```csv
arm,epoch,sample
original,1,a
original,1,b
original,1,c
original,1,d
original,1,e
rearranged,1,e
rearranged,1,a
rearranged,1,d
rearranged,1,c
rearranged,1,b
```

```bash
paper2trial --lang zh exposure pool.csv order.csv --epochs 1 --batch-size 2 --tail-steps 1 --arm original --arm rearranged --out audit
```

通过 `--arm` 逐个声明所有预期方案能识别整组缺失。省略该选项时只核对输入中出现的方案。输入要求 UTF-8 CSV，按示例排列字段。输出到空目录。`exposure.html` 供查看，`exposure.json` 供复核。原始 ID 不写入输出，组名和方案名会保留。

## 手算对照

原方案依次得到三个批均值 1、5、8。各步等权时均值是 14/3，样本总体均值是 4。B 组占总体 40%，在每步等权下占 50%，末步占 100%。三者回答的问题不同。批大小为 B、末批大小为 r 时，比较等权批均值中的单样本系数，末批是满批的 B/r 倍。只有一步时没有参照满批，该比值为空。

- `step_tv` 比较各步等权后的组比例和总体。`tail_tv` 将最后若干步的样本合并后按个数比较。两者都是各组比例绝对差之和的一半。`tail_mean`、`tail_activity` 在末段按步等权。并列最多的组以名称升序取第一名。
- `order_sha` 保留完整顺序。`batch_order_sha` 忽略批内次序。`partition_sha` 还忽略批次顺序。`final_batch_sha` 只比较末批成员，`final_order_sha` 还检查其顺序。报告按轮给出完整指纹，并逐方案汇总。
- 要验证记录是否改变，另存初次生成时的 `pin`，调用 `exposure.verify(report, pool_rows, order_rows, pin=saved_pin)`。表中数值按浮点数解释。总体行次序不影响指纹。

仅支持固定批大小且保留末批的完整单次遍历。分布式重复填充、丢弃末批、变长采样、梯度累积、加权损失要先单独核对训练契约。工具无法通过日志确认文件是否真的来自 TRAIN，也无法由顺序推出实际梯度、收敛或因果效果。不要向工具提供测试记录。

可以从[顺序研究配置](../profiles/ordering.toml)开始查论文。配对实验完成后，可另外用[追查配置](../profiles/ordering-followup.toml)找失败机制和对照。

## Audit minibatch exposure

Use the two CSV files and command above with `--lang en`. Log actual TRAIN sample IDs in optimizer order, together with one fixed group, scalar value and activity fraction per sample. Every arm must visit the same pool once per epoch with one fixed batch size and the remainder retained. Supply all planned `--arm` values to detect a missing arm. Omit them to inspect only observed arms. Epochs start at one. Never include TEST data.

The first schedule has batch means 1, 5 and 8, an unweighted step average of 14/3 and a population average of 4. Step TV uses equally weighted batch proportions while tail TV uses example counts within the last requested steps. Each is half the sum of absolute group-share differences from the pool. Tail mean and activity average the tail step means. The final-to-full ratio measures relative coefficients in an equal average of batch means. A lone batch has no comparator.

Use the full JSON digests to distinguish exact order, order of batches, partition, final membership and final order. Verify against the original pin with `exposure.verify`. The HTML shows shortened digests. De-identify group and arm names before sharing. Inspect the sampling contract separately for gradient accumulation, reweighting, padded distributed draws or dropped batches. The audit cannot establish label provenance, predict an optimizer response or show a causal improvement.
