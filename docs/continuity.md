# 连续窗口够不够

给定采样格、每窗所需格数和已锁定的时间边界，先检查能否在真实缺口之间取得足够多的**同时完整、互不重叠**的窗口。用 `continuity` 在本地核对可用区间。只接收 TRAIN 或专门的开发数据，无功率和类别标签。数据用途由调用者保证，软件无法根据文件名证明切分正确。

假设每 100 格恰好缺 1 格，其他 99 格都完整。长期完整率可达 99%，但 100 格连续窗始终为零。再如需要长度 4 的两个窗，区间 [0,4) 和 [9,13) 各能放一个，却不能共用同一套每 4 格开始的网格。

## 运行

将示例保存为 `availability.json`。区间用整数格编号，左闭右开。给每户、每设备等独立的比较对象登记一个组合，列出全部必须同时可用的通道。时间段按起点升序排列且互不重叠。通道内相邻区间视为连续，拒绝重叠和倒序，空列表表示该通道完全缺失。不要因覆盖率低就先删掉组合。

```json
{
  "study": "Two periods",
  "split": "DEVELOPMENT",
  "width": 4,
  "phase": 0,
  "cases": [{
    "case": "A",
    "periods": [
      {"period": "fit", "start": 0, "stop": 10, "minimum": 1},
      {"period": "later", "start": 12, "stop": 20, "minimum": 1}
    ],
    "channels": [
      {"channel": "input", "available": [[0, 20]]},
      {"channel": "response", "available": [[0, 4], [13, 17]]}
    ]
  }]
}
```

```sh
paper2trial --lang zh continuity availability.json --out report
```

示例在前段必须从余数 0 开始，后段必须从余数 1 开始，报告判断为无统一偏移。`report/continuity.html` 便于查看每个时段，`report/continuity.json` 含每个组合的原始计数、判据和摘要。输出目录须为空。复核时使用原始输入和另存的指纹。指纹不等于第三方时间戳。报告省略可用区间本身，但仍含组合名和统计量，分享前需复查。

## 如何读

1. 先求所有通道的可用区间交集，再与每个时段相交。边界外与时间段之间的格一概不用。`fixed` 按预定网格计算，合法起点 s 满足 `s % width == phase`，整窗必须落在一个连续段内。这是实际方案使用的计数。
2. 一个长 r 的连续段，长 L 的窗口允许 `max(0, r−L+1)` 种重叠起点，最多放 `floor(r/L)` 个任意起点的互不重叠窗口。后者可从段首顺次取窗达到。分别求和得到 `sliding` 和 `disjoint`。把前者当成独立预算会高估可行性。
3. 对每个连续段的 m 个合法起点，任一余数至少得到 `floor(m/L)` 个，其余 `m % L` 个落在从段首余数开始、允许环绕的短区间。用端点扫描累计每个余数的计数，计算单时段峰值与达到配额的偏移数量，不按总时长或窗口宽度开数组。
4. 时段间求可行余数交集，得到每个组合的 `feasible_offsets`。再跨组合求交，得到 `summary.common_offsets`。各段峰值可以来自不同偏移。跨组合交集仅在各组合使用相同时间原点、相同格长时有意义。若每个组合时钟独立，只解释组合内结果。

| 组合判断 | 含义 |
|---|---|
| `fixed` | 预先指定的网格在全部时段达到配额 |
| `insufficient_disjoint` | 至少一个时段即便任意移窗仍不够 |
| `no_common_offset` | 任意放置可行，但没有统一的网格偏移能满足全部时段 |
| `fixed_shortfall` | 存在可行网格，已登记的网格不足 |

这些诊断不能用来事后更改原点、填补缺口或重定义主要人群。合格仅表示存在完整片段，不能证明有足够开机样本、泛化可靠或任何算法有效。盲请求研究中，完整性清单仅供独立核验，不能交给选片策略。需要保留申请失败的付费成本。进一步看[抽取长度](spans.md)与[状态支持](support.md)。

## Can the calendar supply intact windows?

Run `paper2trial --lang en continuity availability.json --out report` on the example above. State availability only, in ordered, disjoint half-open integer ranges on one clock. The command intersects all required channels before counting complete windows wholly inside each period. It excludes TEST by contract. The caller remains responsible for provenance.

Only the registered offset counts toward the protocol. The example has one valid window in each period, but they require incompatible offsets. Sliding starts may overlap, freely placed disjoint windows can drift across gaps and period peaks can occur at different offsets. The report counts offsets meeting all quotas without recommending a new origin. Compare the original input and preserved pin through `continuity.verify(report, spec, pin=pin)`. Keep coverage audits away from a blind acquisition policy and retain failed cases.
