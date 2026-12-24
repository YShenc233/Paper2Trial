# Paper2Trial

Paper2Trial helps a researcher decide **what to read, what to implement and which result deserves replication**. It combines a searchable bibliography, versioned evidence for candidate repositories, an offline topic model and a validation-only experiment ledger.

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

## A broader search

```bash
python -m pip install -e ".[links,semantic,topics]"
paper2trial sync --years 2022:2026 --dblp 2026-12-01 --paperlists --pwc --codegraph
paper2trial sync --years 2022:2026 --crossref
paper2trial index --years 2022:2026
paper2trial embed --fetch-model --linked-only
paper2trial scout profiles/nilm-scout.toml --semantic --audit --out reports/run1
```

Check `latest-sync.json` for provider failures. A release date selects an existing monthly snapshot. Refresh mutable feeds with `--refresh`. Index the full desired scope each time. The database reconciles partitions, while the original snapshots stay local. Once a new tagged release is available, download that release and rebuild. An omitted dataset can leave the active index.

The task file defines available inputs, targets, keywords and transfer mechanisms. The scout file adds independent research questions. Retrieval merges lexical and semantic ranks and exposes the score components. The scope registry is editable. Secondary tracks and unverified submissions remain separate. Treat missing records, ambiguous identifiers and unmatched repository links as open questions.

## A research handoff

The packet contains a structured evidence file and a decision template. Inspect each source, identify a mechanism and write the cheapest test that could disprove it. Use `paper2trial check reports/run1/review` to validate your notes. Record compatible licenses and exact revisions before adapting code. The package does not run programs found in a bibliography.

```bash
paper2trial plan reports/demo/plan.json --out reports/plan
paper2trial review reports/demo/plan.json reports/demo/records.jsonl --out reports/evaluation
```

Training is handled by your own trusted adapter. A result row must include the plan fingerprint, information set, data partitions, budget, seed, validation-only attestation and metrics. The comparison keeps a fixed denominator, counts missing trials and reports vetoes and the worst case. Follow up on a distinct validation split. Hold test data until the final protocol is locked.

[Source notes](sources.md) · [Experiment interface](experiments.md) · [Review workflow](agent.md) · [中文](../README.md)
