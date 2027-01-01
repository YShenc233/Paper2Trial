# Paper2Trial

**Can a missing reading reverse the winner?** [Check interval labels and missing observations](reading-audits.md). Inspect coverage and label flips, bound paired MAE gains on fixed forecasts and find the shortest outage that could erase a site's lead.

**Does better minute-level accuracy imply a better energy total?** [Audit paired errors at nested time scales](energy-scale.md). In the two-site example a 3 W advantage reverses after four minutes. Inspect individual and aggregate rankings, cancellation and retained partial blocks.

**Can two losses of 9 hide a training cost?** [Cross the training and validation inputs](replay.md). In a synthetic two-site example training on replay adds one unit of loss. Validation on replay hides that increase. The audit checks frozen model and input traces, the cost of each change and local ranking reversals.

**Can the same choice accuracy hide a reversal?** [Record the policy first](choice.md), then audit multiple validation periods. In the example, three of four choices are correct both times. Average gain moves from −1 to +0.75 when the cost of one error falls. The report also checks common units, deletion sensitivity and random reassignment within groups.

**Could the same overall prevalence support the opposite ranking?** Run `paper2trial composition examples/composition.json --out reports/mix`. In the [two-unit worked example](composition.md), the candidate leads by 0.95 W. Equalizing activity within the group reduces the lead to 0.25 W. Swapping the two rates puts the control ahead by 0.45 W. Conditional errors and group totals stay fixed. The JSON includes exact fractions for the smallest reallocation that achieves a tie. This is a sensitivity check on paired summaries.

**Can a better ranking change the allocation at all?** After `quota-plan`, run `paper2trial quota-feasibility reports/early/plan.json --out reports/room`. The [five-machine example](quota-feasibility.md) moves one third of an expected slot. The current eligibility rules allow at most five sixths. Ties and missing priorities are shown separately. No later outcomes are required.

**Could a missing result reverse the ranking?** Freeze the two designs in `examples/quota-design.json` and `examples/quota-wait.json` with `quota-plan` in `reports/priority` and `reports/wait`. Then run `paper2trial quota-contrast reports/priority/plan.json reports/wait/plan.json examples/quota-contrast.json --bound 2 --out reports/contrast`. The [five-machine example](quota-contrast.md) favors plan 2 on the four observed pairs. An absolute gain of 1.25 on the remaining machine can produce a tie. With a bound of 2 the full mean gain ranges from −0.4333 to +0.1. Omit the bound to report unknown effects without guessing. Both plans share the same validation rows, support and regional quotas.

**Can one group decide which model wins?** Run `paper2trial cost-window examples/cost-window.json --out reports/first-comparison`. The [four-machine example](cost-window.md) favors the candidate for every relative cost from zero up to three, excluding three. Remove machine B and the mean gain becomes −1/3 at every weight. Check the original ratio, individual gains and omission ranges before drawing a conclusion. This diagnostic holds validation predictions fixed.

**Who benefits from an extra calibration slot?** Run `paper2trial quota-plan examples/quota-design.json --out reports/early` before looking at later outcomes. Then run `paper2trial quota-score reports/early/plan.json examples/quota-outcomes.json --count --out reports/late`. In the [worked example](quota-replay.md), extra time goes to the highest priorities in each region. The expected validation error is 5.2083 versus 4.5417 under a uniform draw. Missing outcomes still consume slots. The report compares paired measurements on common support for this cohort. It assumes equal costs and no interference between units.

[Ticket workflow](tickets.md) · [Example cards](../examples/tickets.json) · [Matched component checks](experiments.md#验证模块是否有效)

Independent workers can claim implementation, testing and review tickets from one local SQLite file. The host supplies trusted worker identities, authorization and a measured balance above the reserve. A rejected version needs a fresh test and review. To require positive evidence for a component, set `component_checks` in the plan before running. Missing pairs prevent replication. A tie or loss on the prespecified mean holds the candidate. Inspect the reported worst change and loss count as well.

![Paper2Trial. The measured peak of 70 watts is predicted as 20 watts by a lower-error candidate.](assets/overview.svg)

Paper2Trial connects a local literature index, code provenance and paired experiments. Run `paper2trial team examples/team.json --cards examples/team-replies.json --out reports/team` after installation. Open `reports/team/team.html`. In this synthetic example, mean error drops from 14.375 W to 8.75 W while the share of energy recovered at the right time falls from 85% to 30%.

The CLI replays evidence. A trusted host can use [LiveRound](../src/paper2trial/team_live.py) after explicit permission, with separate checks for training. Read the [team protocol](team.md), [credits and integrations](credits.md) and [Chinese walkthrough](../README.md).

**Check a partially available service.** Run `paper2trial allocation examples/allocation.json --count --out reports/service` with a [complete paired design](../examples/allocation.json). Each evaluation case has a candidate and reference score with the service both off and on. Keep the support digest, budget and seed fixed. Cases switch together within a group. Groups receive equal weight. For every number of enabled groups, the [report](allocation.md) shows attainable extremes, the uniform-subset mean and bounds after dropping any one group at fixed coverage count. Optional exact win and tie counts support up to 30 groups. A favorable mean can conceal a reversal at intermediate coverage. This finite comparison assumes no interference between groups. It gives no guarantee on new groups.

**Trace a paper to a trial.** Run `paper2trial lineage inventory.json --out reports/lookup` on a [local inventory](lineage.md). The two searchable pages separate candidate experiments from uses as controls or ablations. The JSON maps paper IDs to exact review cards and registered methods. Multiple reviews of one packet are allowed, but one review must cover all cited cards of a run. Validation decisions are recomputed from the recorded matrix. Missing jobs and interruptions stay visible. Check additional scientific criteria separately. The index checks archived receipts only and never executes or verifies the current trainer.

**Research ahead of training.** Prepare independent falsifiable comparisons while a finite batch runs. Count only accepted, detached jobs toward unattended time. Review compact results at intervals and prioritize new reading from the most informative failure. At or below the user's reserve, stop AI work and leave the approved training queue running.

Run `paper2trial queue examples/queue.json --replay --out reports/queue` for an offline example. For a live assessment, supply a fresh UTC observation, the remaining and reserved percentages and a FIFO snapshot, then omit `--replay`. A missing, future or expired observation suspends research. Always honor `stop_research`. Check quota again before spending. The command estimates when a worker becomes free and when each pool finishes under two concurrent wall-time scenarios. It neither launches jobs nor accesses a quota service. See the [schema and handoff](queue.md).

Run `paper2trial changes examples/changes-earlier.json examples/changes-later.json --out reports/changes` to compare two inventories. Only changed entries appear. Missing identifiers, protocol revisions, decreasing counts and revised screens require verification. Validation studies can supply a primary comparison. Locked evaluations carry counts only. Results remain untrusted until checked against the original evidence. The [inventory format](changes.md) documents the decision rules.

Paper2Trial helps a researcher decide **what to read, what to implement and which result deserves replication**. It combines a searchable bibliography, versioned evidence for candidate repositories, an offline topic model and a validation-only experiment ledger.

**Running more than one machine?** [Check parallel queues](fleet.md#english) for duplicate work and missing heartbeats. A 70-hour queue running alongside an 80-hour queue still leaves a two-hour shortfall for a three-day absence.

If a later training stage depends on an earlier one, [audit the remaining reserve](reserve.md#english). Separate confirmed work from later stages that still require successful handoff. A failed or unverified stage removes its entire suffix from the estimate.

## Quick start

Use Python 3.11 or later with SQLite FTS5. Run these commands from the repository root.

```bash
python -m pip install -e .
paper2trial demo --out reports/demo
paper2trial sync --years 2025 --paperlists --venue ICLR
paper2trial index --years 2025
paper2trial rank --task profiles/nilm.toml --out reports/reading
```

The offline demo uses synthetic records. Open `review.html` to see how a comparison with missing recall or a deceptively good silent predictor is handled. The single-venue example downloads public metadata. Choose a new output directory for each review.

[Review a code queue](triage.md#reading-queue) across renamed repositories and pinned commits. A manual judgment belongs to one paper and one revision.

Use `trace-code --linked --papers reviewed.json --reuse prior/trace.json --plan-only --out plan` to preview indexed targets offline. Omit `--plan-only` to inspect up to `--limit` fresh roots. Previously pinned checks cover only unchanged targets. New associations require a new read. Review partial scans, missing projects and permissions independently. [Workflow](linked.md).

For software outside GitHub, use `deposits --papers selected.json --out preview` with 1–20 indexed papers. The default preview is offline. Add `--online` and a fresh output folder to query DataCite with public title phrases and paper DOIs. Add `--inventory` to read Zenodo file metadata for matched versions. Optional `--watch` screens publication updates. Separate concept records, references, title matches and declared links. See [limitations](deposits.md) for caps and failed queries. Always verify the implementation and license before reuse.

[Audit timed operations](efficiency.md#device-timing-audit) against a pinned benchmark grid. Compare serialized calls on one device separately from concurrent training wall time. Missing or overlapping rounds remain visible.

[Check process isolation](isolation.md#replay-and-process-isolation) with independent serial and concurrent TRAIN replays. Detect cross-instance parameter sharing and withhold throughput comparisons when evidence disagrees.

[Repository-first discovery](trace.md#repository-first-discovery) checks public README and source paths at pinned commits. Inspect leads, mentions and name collisions separately.

[Dual retrieval](blindspots.md#dual-retrieval) keeps titles missed by one ranking and separates incomplete abstract coverage from rank changes.

After updating the index, use [reading-changes](reading-changes.md#english) on two fixed-query snapshots to isolate papers that need review. It compares the recorded code evidence and full reading text fingerprints offline.

## A broader search

```bash
python -m pip install -e ".[links,semantic,topics]"
paper2trial sync --years 2022:2026 --dblp 2026-12-01 --paperlists --pwc --codegraph
paper2trial sync --years 2022:2026 --crossref
paper2trial sync --years 2022:2026 --pmlr
paper2trial sync --years 2022:2026 --anthology --rss
paper2trial sync --years 2026 --programs
paper2trial index --years 2022:2026
paper2trial embed --fetch-model --linked-only
paper2trial scout profiles/nilm-scout.toml --semantic --audit --out reports/run1
```

Use `--pmlr --venue ICML` for one series, or omit `--venue` to check all 13 supported [PMLR series](https://proceedings.mlr.press/). The reader matches the official volume label and meeting year, excluding similarly named workshops. It records the metadata year separately and stores the original BibTeX with a digest. Identical repeated keys collapse. Conflicting fields and malformed articles fail the update before replacement. Prefaces stay in the secondary lane. A missing volume means the catalogue had no exact match.

Check `latest-sync.json` for provider failures. A release date selects an existing monthly snapshot. Refresh mutable feeds with `--refresh`. Index the full desired scope each time. The database reconciles partitions, while the original snapshots stay local. Once a new tagged release is available, download that release and rebuild. An omitted dataset can leave the active index.

The task file defines available inputs, targets, keywords and transfer mechanisms. The scout file adds independent research questions. Retrieval merges lexical and semantic ranks and exposes the score components. The scope registry is editable. Secondary tracks and unverified submissions remain separate. Treat missing records, ambiguous identifiers and unmatched repository links as open questions.

The [ACL Anthology](https://aclanthology.org/info/development/) reader ingests main, long and short volumes for ACL, EMNLP, NAACL, EACL, COLING and LREC starting in 2022. Count the joint 2024 LREC–COLING volume under COLING once. For a replay, pass a full lowercase commit ID after `--anthology` and request only known venue-years. Omit the ID to resolve the current master once through the GitHub API and discover available XML files. A truncated directory listing fails the source. The pinned reader skips the listing, so a missing file is an explicit failure. The [RSS proceedings](https://roboticsproceedings.org/rss22/) reader imports titles and paper pages for the 2022–26 Robotics: Science and Systems meetings. It does not follow arbitrary links in the proceedings.

Use `--programs` for 16 reviewed sources in 2026. [ICSE](https://conf.researchr.org/track/icse-2026/icse-2026-research-track) covers the research acceptance list. [AutoML](https://2026.automl.cc/accepted-papers/) includes Methods and ABCD. [ACM MM](https://2026.acmmm.org/site/technical-programme.html) links each oral to its matching poster. The [CIKM schedule](https://cikm2026.diag.uniroma1.it/cikm-program/CIKM2026_program.html) supplies five tracks with DOIs. Report the main MM and the full, short and applied CIKM papers as indexed. CIKM resources and demos stay separate. [CoRL](https://2026.corl.org/program/accepted-papers) has 687 accepted posters. All 21 orals and 72 spotlights must match a poster by forum ID, title and both presentation locations. [ICDM](https://icdm2026.neu.edu.cn/DetailedSessions/list.htm) lists 241 research and 83 applied papers across 34 in-person sessions. Treat this schedule as indexed and leave total acceptance unknown. The other sources are [BMVC](https://bmvc2026.bmva.org/proceedings/), [ICASSP](https://cmsworkshops.com/ICASSP2026/papers/accepted_papers.php) and [RecSys](https://recsys.acm.org/recsys26/contributions/). Only RecSys long and short research papers enter the accepted lane for that conference. ICASSP lists can include journal presentations.

[MobiCom](https://www.sigmobile.org/mobicom/2026/accepted.html) lists 88 accepted papers. [ACML](https://www.acml-conf.org/2026/program/sessions.html?v=20261215) has 114 conference listings, 32 journal presentations and 44 encores. Only conference listings enter the index. [IEEE Big Data](https://bigdataieee.org/BigData2026/program/schedule/) has 207 indexed papers. The 30 industry and government entries and six demos stay separate. [Four Crossref volumes](editions.md) add IROS, SmartGridComm, the SIGGRAPH Asia conference papers and SDM. Every DOI must match the reviewed set. Exclude 20 pieces of front matter by DOI and title. Two IROS records share a title and have different DOIs. Both remain in the snapshot and their group is ambiguous. For each update, check coverage and the effect on the shortlist. A new listing alone cannot establish relevance or reproducibility.

Before refreshing, save a consistent SQLite backup. Run `editions --prior previous.sqlite3 --out changes` to compare two indexes, inspect shared titles and review retired code links. The comparison never reassigns a link. [Worked example in Chinese](editions.md).

Inspect `latest-sync.json` and per-file receipts. A failed refresh leaves the last good partition usable. Separate storage roots keep two revisions available. Rebuild for the entire comparison period after updating. These readers establish bibliographic inclusion. They do not certify peer-review decisions, repository ownership, a license or runnable code.

## Prepare a review from annotated code

Use [handoff](handoff.md#offline-handoff) to keep a paper, a pinned implementation, the inspected line range and the new task together. It writes an offline reading report and fresh decision cards. Every card starts unapproved.

## Check for publication notices

Download a version of [Retraction Watch via Crossref](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/) and record its date and revision. The command reads the local CSV and the existing catalog without network access.

```bash
paper2trial notices --watch retraction_watch.csv --papers shortlist/papers.json --out results/check-01
```

Omit `--papers` to check the published catalog. The JSON and HTML reports distinguish explicit withdrawal or retraction signals from updates requiring review. These include corrections, concerns, reinstatements, notices themselves and ambiguous DOI associations. The optional `screened.json` keeps unmatched items in their original order, including papers with no usable DOI. Examine those separately. Check the publisher directly before relying on a paper. Updates can lag or have missing identifiers. English title rules have limited coverage. A missed match provides no assurance of validity.

## A research handoff

The packet contains a structured evidence file and a decision template. Inspect each source, identify a mechanism and write the cheapest test that could disprove it. Use `paper2trial check reports/run1/review` to validate your notes. Record compatible licenses and exact revisions before adapting code. The package does not run programs found in a bibliography.

```bash
paper2trial plan reports/demo/plan.json --out reports/plan
paper2trial review reports/demo/plan.json reports/demo/records.jsonl --out reports/evaluation
```

Training is handled by your own trusted adapter. A result row must include the plan fingerprint, information set, data partitions, budget, seed, validation-only attestation and metrics. The comparison keeps a fixed denominator, counts missing trials and reports vetoes and the worst case. Follow up on a distinct validation split. Hold test data until the final protocol is locked.

[Source notes](sources.md) · [Experiment interface](experiments.md) · [Review workflow](agent.md) · [中文](../README.md)


## Program coverage and screening reliability

After indexing DBLP or other public feeds, request a bounded number of missing abstracts from OpenAlex. The query contains public DOIs only. Rebuild the whole configured index, including any custom sources, to merge the verified supplements. Rebuild affected embeddings. Reconcile official KDD program tracks separately from the general bibliography.

```bash
paper2trial enrich --years 2022:2026 --venue KDD --limit 500
paper2trial index --years 2022:2026
paper2trial kdd --years 2022:2026 --out reports/program
paper2trial rank --task profiles/nilm.toml --program reports/program/program.json --track research --out reports/research
```

The same program filter works for `hybrid` and `topics`. Every topic report includes an offline `topics.html` browser with annual shares, denominators, example links and unassigned records. Coverage varies by source and year. Accepted papers alone cannot establish acceptance probabilities.

Review packets bind the task and the evidence together. Reread old decisions and issue a new packet if the input contract changes. Code adaptation requires a recent repository check, full revision and explicit attribution and license review. The CLI never executes a cited implementation.

Use `paper2trial stability policy.json short long --out reports/stability` to audit one-seed short runs. Each directory must have a plan and observations. Specify all cases, shared methods, baseline, primary score, allowed budget changes and screening requirements [before training](experiments.md). The report includes tie-aware Kendall correlation, top-k overlap, absolute regret from picking early, and reference wins against the null. A weak reference or reversed rankings restrict the short run to diagnostics.


## Reusing a completed review

```bash
paper2trial carry reports/run1/review reports/run2/review --out reports/reconciled
paper2trial check reports/reconciled
```

The first argument is a completed review and the second is a fresh unreviewed packet. This creates a third directory containing the evidence, decisions, per-work changes and a searchable HTML review. The default is exact evidence equality within the same task. Use `--allow-rank-changes` only to tolerate changes confined to retrieval neighbors. Changed sources, license checks, repository revisions and task contracts still require review. Expired code adaptations cannot be reused. Rebind the experiment separately. Carry does not run any code from the reviewed repositories.

## Integrating a trusted trainer

Use `bind` to join approved decisions, named local source files and an explicit experiment matrix. See the [registry and Python example](bridge.md). The host program passes its own function to `run_bound`. The framework never imports an implementation from a paper or a review string. The function receives a job and a copy of the budget. Return only the observation fields. Provide a finite job limit and place a `STOP` marker in the registered directory to stop between jobs. Prior successes, explicit failures and stopped results stay in the record. Source digests detect drift. They do not authenticate a reviewer or enforce data isolation.


## Which population did you evaluate?

```bash
paper2trial populations examples/populations.json --out reports/populations
```

Each case describes one fit and the evaluation population for that fit. Supply `[unit, start, end]` using stable string IDs and nonnegative integer half-open intervals. Give all data that influenced fitting, including adaptation and known pretraining. Use the original common timeline and include actual feature and target support. Recording a shared fit separately for each task can hide overlap unless every case includes all sources of that fit.

The `unseen` claim requires no fitted data for any evaluation unit. The `later` claim requires prior data from each evaluation unit with all fit intervals ending before or at evaluation. The `describe` setting also permits earlier or interleaved ranges. Shared observations and insufficient `gap` always flag a case. Within-side intervals are merged first. Units are deduplicated by namespace and normalized ID. Different source systems with common people need explicit entity resolution. Missing data lineage, aliases and broken clocks remain outside the audit.

The JSON and HTML reports include mixed populations and distinct units, without loading predictions. Exit codes are 0 for a clean audit, 1 for recorded issues and 2 for invalid input. The number of unique units is not a proof of statistical independence.

## Training sample integrity

The [sampling and constant-signal checks](quality.md) are local TRAIN-only audits. Run `paper2trial sampling draw.csv --out reports/draw` with one row per (series, tick). A blank weight means the observation was absent. A zero-weight observation remains in the draw. Separate deliberate removals from incidental turnover and compare normalized mass on common observations. Use `paper2trial plateaus bins.csv --step 8 --duration 3600 --floor 50 --out reports/static` for a fixed grid. Missing bins break a run. Exact equality is a reason for source review. Neither command filters a dataset.

For simple random samples without replacement inside fixed strata, [pair_sample](coupling.md) keeps the maximum feasible number of surviving training IDs in their original positions. The returned set has the stratified law under the stated assumptions. Order is deliberate. Compare a second fit on the very same weighted IDs after re-sorting. Use `pip install -e ".[sampling]"` for this Python API.

## Which trials should continue?

[Check time regimes](eras.md#audit-train-coverage-over-time) before screening. Compare the proposed training subset with the available periods, flag mixed blocks and optionally apportion a separate list under the original budget.

[Check minibatch exposure](exposure.md#audit-minibatch-exposure) across exact TRAIN permutations. Audit the last steps, incomplete batches, group shares and sample membership.

[Compare recorded identities](identity.md#compare-recorded-identities) to distinguish matching input sets, matching predictions and matching scores across a completed validation matrix.

[Paired interactions](interaction.md#paired-interactions) compare a change on four matched arms with seed, case and unit summaries.

[Check gains at different event rates](prevalence.md#when-a-lower-loss-hides-worse-event-detection) and inspect which cases get worse on events.

[Count intact windows before training](continuity.md#can-the-calendar-supply-intact-windows) and distinguish a fixed-grid shortfall from impossible disjoint quotas.

[Compare short and long archive requests](spans.md#fixed-time-different-request-lengths) with common eligibility, split-safe plans and post-hoc support checks.

[Quantify the risk of missing a rare label](support.md#label-support-at-a-fixed-budget) under equal annotation budgets with finite-population TRAIN counts.

[Seal a shortlist](shortlist.md#audit-a-continuation-rule) from early VALID scores and a later plan. Replay every method, including those that would be dropped. Verify training prefixes and quantify the cost of pruning separately from the cost of choosing one model for multiple outcomes. The offline table keeps per-case results and the exact random-subset expectation together.

## Follow up on counterexamples

Run [followup](followup.md#follow-up-from-a-completed-comparison) on a complete bound experiment. Identify ties against negative controls, repeated sample fingerprints, support failures and subgroup reversals. Route those observations to a new local search with your own vocabulary. The report preserves the registered decision and the post-hoc differences separately.

## Which cases paid for a validation win?

Check [random pairing opportunities](matching.md) before attributing an augmentation result to the model. Separate low probability from structural exclusion under a fixed eligibility rule.

Plan [integer label counts](ordinal.md) under a fixed budget, per-stratum bounds and uncertain residual standard deviation order. Verify the exact worst case before sampling.

Audit [repeated validation coverage](reuse.md) across studies with different windows, budgets or methods. Distinguish new coordinates from new units and preserve the original verdicts.

Use [tradeoffs](tradeoffs.md) to inspect wins, costs and unresolved checks on the same paired cases. Original decisions stay visible. A gain on one case cannot fill a missing outcome on another.

## Repeated validation contrasts

Use `paper2trial contrast policy.json early late --out reports/repeat` to compare a single candidate to the original control and registered rivals. Each folder holds a plan and its records. Only the half-open `budget.valid_percent` interval and optional snapshot pin can vary. [Create a policy](contrast.md) with plan pins, case and median gain thresholds, a final endpoint and an optional proxy before seeing outcomes. The report distinguishes gains on a proxy from changes in the endpoint. Check the intersection of winning cases across all periods and comparators. A favorable decision calls for a new evaluation. Range and ID checks alone cannot establish independent units or rule out data leaks in the upstream trainer.

## Joint case checks

Declare optional `safeguards` before looking at outcomes. Each named rule has an integer `min_cases`, with natural-unit `bounds`, minimum percent improvements `gain_pct`, or both. Bounds follow each metric's declared direction. For example, `{"name":"usable","min_cases":3,"bounds":{"recall":0.6},"gain_pct":{"mae":-2}}` requires the same three cases to achieve at least 0.6 recall and at most a 2% MAE regression. Equality passes. Metrics are compared on paired seed means. A missing required value on either side or an undefined percent blocks a complete verdict. Keep zero-support values missing with a reason. List controls that cannot advance in `diagnostic_only`, excluding the reference. Existing plans without these options keep their original fingerprints.
