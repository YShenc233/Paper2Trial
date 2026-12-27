# When power and energy disagree · 逐点准，整段也准吗

Consider two sites that each draw 10 W at every minute. One predictor alternates between over- and underestimates of 4 W. A second predictor is always high by 1 W. The second is better on every single tick. Add the four minutes together and the first is exactly right.

两个站点每分钟都用 10 瓦。方法一交替高报或低报 4 瓦，方法二始终高报 1 瓦。方法二逐格更准，但方法一算四分钟电量完全准确。两个站点的区别仅在于方法一的误差何时换方向。

| Block length · 块长 | First · 一 | Second · 二 | First minus second · 差值 | Units with a reversal · 反转单位 |
|---|---:|---:|---:|---:|
| 1 minute | 4 W | 1 W | +3 W | 0 / 2 |
| 2 minutes | 2 W | 1 W | +1 W | 1 / 2 |
| 4 minutes | 0 W | 1 W | −1 W | 2 / 2 |

## Run the synthetic example · 本地合成例子

Run from a checkout with Paper2Trial installed. The [policy](../examples/energy-policy.json) declares both method names, sampling period, segment support and block lengths. Record the policy fingerprint before opening the [development observations](../examples/energy-valid.json). The example has no external dependencies beyond the base package.

在已安装项目的仓库根目录运行。先登记两种方法、采样周期、各段范围和分块长度，再读开发观察。实际项目使用第一条命令返回的指纹，输出目录须为新目录。下列指纹只对应示例。

```sh
paper2trial energy-lock examples/energy-policy.json
paper2trial --lang zh energy-scale examples/energy-policy.json examples/energy-valid.json --pin 7e59d02e09d698dbe418c3e9219c302320d0893bb7a25a216170e1f998d85520 --out reports/energy-example
```

Open `energy.html` to compare the two methods. Use `--lang en` and a fresh output directory for English. The accompanying `energy.json` contains fingerprints, unit summaries and scale comparisons. Sample arrays stay in the input. Keep identifiers and summaries private when they could identify participants.

## Accounting · 怎样计算

For one unit let e be the predicted power minus measured power in watts. Each tick represents exactly s seconds. For blocks B containing a total of n ticks, calculate the following quantities.

```text
equivalent error (W)       = sum_B abs(sum_in_B e) / n
absolute block error (Wh)  = sum_B abs(sum_in_B e) * s / 3600
cancelled (Wh)             = single-tick absolute Wh - absolute block error (Wh)
```

The Wh column sums absolute errors across blocks of one unit. It is neither a mean per block nor signed consumption. Equivalent W at one tick is MAE. Wider nested blocks can only decrease that equivalent error because positive and negative residuals may cancel. The decrease equals twice the smaller of the excess and deficit energies in each block, summed over blocks. Both curves can fall while their order reverses.

等效误差先在块内把有正负号的误差相加，再取绝对值。按单位内全部格数归一化，最后各单位等权。Wh 列把每块的绝对电量误差加起来。嵌套的分块越宽，相反方向的错误越容易抵消。绝对误差减少的电量等于每块多报与少报两者中较小一项的两倍，再把各块相加。两个模型都可能越算越小，但相对位置会改变。正差值表示第二个方法误差较小，只有严格变号才算反转，平局单列为零。

## Contract and boundaries · 输入边界

- Use one set of paired predictions per invocation and a common, complete nonnegative target. `partition` is `train` or `valid`. Each sequence holds finite, nonnegative numbers in watts. Pair method identifiers by name. Missing segments, extra segments and unequal lengths cause an error.
- `period_s` is a positive integer. `start` is a nonnegative grid index, `count` is the number of samples. Each interval is half open. Split at gaps and changes of sampling period. Use a separate plan per period. Windows cannot overlap within a unit.
- Start `block_ticks` at 1, then provide increasing integer multiples of the preceding length. Blocks restart at every declared segment. A short final block stays in the sum. Even touching segments remain separate. No interpolation, extrapolation or cross-gap cancellation is performed.
- Gains, sums and comparisons use exact rational values of the supplied numbers. Printed numbers are rounded. `verify(plan, observations, report, pin=...)` repeats the audit. Commit the pin independently. The checker cannot know whether a file was collected prospectively or whether the declared timestamps are correct.
- Each unit contributes equally to the overall error. One large unit never takes extra votes. These are descriptive comparisons at the registered scales. The audit does not estimate bills, annual savings, event accuracy or model superiority in new populations.

每次输入一组配对预测和同一份目标。每格代表固定秒数的平均瓦数。起点用格号，长度用格数。遇缺口断段，每段重新开始分块，尾段保留，不能交叠。只在训练或验证范围检查。不能将短时间内的 MAE 改善直接外推成实际年度账单变化。尤其要保留细格误差，避免两次时间错位碰巧抵消。

[Source](../src/paper2trial/energy_scale.py) · [Regression tests](../tests/test_energy_scale.py) · [CLI tests](../tests/test_energy_cli.py) · [Related input replay audit](replay.md)

A reversal of the overall mean can occur even if no individual unit reverses. Inspect both counts. 总体平均反转也可能来自不同单位的差距变化，即使没有一个单位自己反转。两个口径应同时报告。
