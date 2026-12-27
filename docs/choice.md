# How much did a wrong choice cost?

Three correct choices out of four can be a loss in one period and a gain in the next. In this [synthetic example](../examples/choice-valid.json), the same unit is misclassified twice. Its error penalty falls from 8 to 1. That change alone reverses the average advantage. If a new model chooses correctly more often, check the cost of the remaining mistakes before committing a larger budget.

## Two offline steps

Run these commands in a checkout after installation. Each report requires an unused output directory. Record the first command's fingerprint before opening the validation outcomes. The second command below uses the fingerprint of the unmodified example.

```bash
paper2trial choice-lock examples/choice-policy.json
paper2trial choice examples/choice-policy.json examples/choice-valid.json --pin e6130b27043340ff7604f8d9636fbb57b125d47e1e89285c13b81ad17bdeaace --out reports/choice
```

Add `--lang zh` before `choice` for Chinese headings. The screen summary gives counts and identifiers. Inspect `choice.html` for the paired table and `choice.json` for the missing unit IDs, both method means, diagnostics and fingerprints. Outputs can identify units. Keep them private.

| Validation period | Correct | Fixed best | Chosen | Room for improvement | Cost of mistakes | Gain |
|---|---:|---:|---:|---:|---:|---:|
| Early | 3/4 | 2 | 3 | 1 | 2 | −1 |
| Later | 3/4 | 2 | 1.25 | 1 | 0.25 | +0.75 |

Both periods use the same [committed choices](../examples/choice-policy.json). Removing one unit can turn the later gain into a loss of one third of a unit. A positive mean alone is weak support for generalization.

## Contract

- Use a nonnegative loss with smaller values preferred. Supply exactly two named methods and at least two ordered periods. The policy lists every unit once with a fixed group and one selected method. Use opaque IDs. A unit might be a person, site or task. Avoid counting correlated windows as independent units.
- The validation object must specify `split` equal to `valid` and match the policy metric, method order and period order. Each registered unit needs a row. In its `losses` list, supply one two-number pair per period in method order. For absent paired support use a single `null` in place of the pair. A missing unit row, one-sided missing value, boolean, negative number or changed policy fails the audit. All numbers must be representable as finite report values.
- The caller must establish common timestamps, labels, budgets and preprocessing within each pair. The check sees summaries only. It cannot detect fabricated records, hidden leakage or a policy created after seeing outcomes. A fingerprint binds a snapshot. Use an independent dated record for chronology.
- The CLI refuses changed policy fingerprints before reading the result file. Keep the original fingerprint. Replacing it with a new one after seeing a score invalidates a prospective comparison. Put post hoc analyses in a separate report.

## Reading the report

Every unit has equal weight. Each period has two rows. Available uses complete pairs in that period. Common uses the intersection across all registered periods. Changing support can reverse a comparison. Report both. Explicit missingness does not correct sampling bias.

For each row, let A and B be the two mean losses, C the mean of the chosen losses, and H the mean of the smaller loss *within each unit*. The best fixed loss is min(A, B). H is a hindsight reference using unavailable outcomes. The headroom is min(A, B) − H. Regret is C − H. Their difference equals min(A, B) − C. A positive gain favors the committed choices. Each incorrect choice contributes the absolute gap between that unit's two losses divided by the number of units. Equality counts as a tie. No rounding tolerance is imposed.

The deletion column drops each unit in turn, recomputes the better fixed method and reports the smallest gain. It is undefined for a single unit. Group shuffling keeps the number of choices for each method in each group among the scored units. In a group with fraction p assigned to the second method, its expected loss per unit is (1−p) times the first loss plus p times the second. The comparison can expose a policy that merely recognizes the group. It is a conditional reference, not a deployment rule. No random draws or fitted baselines are required.

Arithmetic uses exact ratios of the supplied Python numbers after JSON parsing. The report displays floating-point summaries. A nonzero summary too small to represent raises an error. Rescale the original losses consistently. A row with no common observations contains only `n = 0`. These diagnostics provide no significance test and no causal interpretation.

See [related work and implementation credits](credits.md) and [registered paired trials](../README.md).
