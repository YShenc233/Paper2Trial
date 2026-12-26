# Did every label arrive before the prediction?

A shared model can see the future even when each site's train and evaluation records appear in the right order. A late-arriving site's training labels may include events after an earlier site's prediction. Freeze one calendar and a receipt convention before pooling anything.

## Try it offline

```bash
paper2trial chronology examples/chronology.json
```

In [the example](../examples/chronology.json), h1 and h2 predict at time 19. The h2 package arrives exactly at 19 and is available to both. The h3 package arrives at 24. A model for either earlier target must exclude h3. A fourth series belongs to a different group and can only see itself.

| Target | Decision time | Allowed packages | Arrive too late |
| --- | ---: | --- | --- |
| h1 | 19 | h1, h2 | h3 |
| h2 | 19 | h1, h2 | h3 |
| h3 | 30 | h1, h2, h3 | none |
| x1 | 3 | x1 | none |

There are 10 possible within-group links including self-links (3² + 1²). Two require future data. Exclusions are a normal audit result. Malformed input exits with code 2.

## Declare a complete delivery

Supply a JSON object containing exactly `version` (integer 1) and `series` (a list of 1–1,000 records). Each record has four fields.

| Field | Meaning |
| --- | --- |
| `id` | Unique across all groups |
| `group` | Only members of this group can share parameters |
| `available_at` | First instant the **whole training package** is usable, including annotation and transfer delays |
| `predict_at` | Instant the target's model is used |

Choose the same origin and time unit for all records. Times must be integers between 0 and 2⁶³−1 inclusive. A receipt at the prediction instant is processed first. When the production system does the reverse, encode the order explicitly using finer time units. Each target needs its own package by prediction time. The audit rejects incompatible declarations. Both identifiers must match `[A-Za-z0-9][A-Za-z0-9_.-]{0,119}`.

## Integrate with a trainer

```python
import json
from pathlib import Path
from paper2trial.chronology import audit_chronology

payload = json.loads(Path("examples/chronology.json").read_text(encoding="utf-8"))
audit = audit_chronology(payload)
sources = {t["id"]: tuple(t["allowed"]) for t in audit["targets"]}
assert sources["h1"] == ("h1", "h2")
assert audit["excluded_edges"] == 2
```

Fit each model from its allowed packages. Save the actual training IDs with the trial and verify that each is allowed. Rebuild any shared scaler, representation or cached feature that might have used excluded labels. Reuse a fit only when the training packages and all other training conditions match.

The return value includes `version`, `n_series`, `n_groups`, `possible_edges`, `excluded_edges` and `targets`. Each sorted target records its `id`, `group`, `predict_at`, sorted `allowed` and `excluded` lists, and `latest_available` among allowed packages. Reordering input leaves the report unchanged.

## Scope

This audit trusts the timestamps supplied. Measurement time can precede label availability by weeks. An excluded link describes a potential failure. Proving that an experiment used it requires checking the training manifest. The audit assumes a single complete delivery per series. For rolling updates, take distinct snapshots at each decision time. Check permission, missingness, preprocessing and evaluation isolation separately.

For evidence about leakage across series see [Hewamalage, Ackermann and Bergmeir, section 3.5](https://doi.org/10.1007/s10618-022-00894-5). For independent experimental units see [allocation bounds](allocation.md). Shared training can change the outcome of a different unit, violating the additivity assumption used in those bounds.
