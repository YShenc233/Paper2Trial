"""Reproducible topic inventories, including noise and actual denominators."""

from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
from importlib.metadata import version
from pathlib import Path
import random

from .fetch import save_json
from .views import export_topics
from .rank import candidates, classify
from .programs import restrict
from .semantic import Encoder, SPACE, REVISION, document, matrix, vector_store


def corpus(db, *, task=None, venues=(), years=(), limit=5000, seed=42, require_abstract=False, works=None):
    """Deterministic reservoir over eligible rows, independent of popularity."""
    if limit < 1:
        raise ValueError("Specify a positive document cap")
    if task is not None:
        stream = candidates(db, task, venues=venues, years=years, limit=1000000, works=works)
    else:
        where = ["status IN ('accepted','journal','indexed')"]
        args = []
        restrict(where, args, works)
        for k, values in (("venue", venues), ("year", years)):
            if values:
                where.append(k + " IN (" + ",".join("?" * len(values)) + ")")
                args.extend(values)
        stream = db.execute("SELECT w.* FROM works w WHERE " + " AND ".join(where) + " ORDER BY work", args)
    rng = random.Random(seed)
    seen, selected = 0, []
    for row in stream:
        if row["doi_count"] > 1 or (require_abstract and not row["abstract"]):
            continue
        if task is not None and not classify(row, task):
            continue
        seen += 1
        if len(selected) < limit:
            selected.append(row)
        else:
            idx = rng.randrange(seen)
            if idx < limit:
                selected[idx] = row
    return seen, sorted(selected, key=lambda x: x["work"])


def cluster(
    rows,
    root: Path,
    *,
    engine="bertopic",
    features="minilm",
    minimum=30,
    clusters=30,
    seed=42,
    threads=4,
    title_only=False,
):
    """Default BERTopic with UMAP/HDBSCAN. Centroid engines are separate controls."""
    import numpy as np
    from sklearn.cluster import MiniBatchKMeans
    from sklearn.feature_extraction.text import CountVectorizer, TfidfVectorizer
    from sklearn.decomposition import TruncatedSVD
    from sklearn.preprocessing import normalize
    from threadpoolctl import threadpool_limits

    if engine == "bertopic":
        if minimum < 2 or len(rows) < max(12, minimum * 2):
            raise ValueError("Increase corpus size, or reduce the minimum density cluster size")
    elif not 2 <= clusters <= len(rows) or len(rows) < 12:
        raise ValueError("Use at least 12 documents and two to N centroids")
    docs = [r["title"] if title_only else document(r) for r in rows]
    if features == "minilm":
        vectors = vector_store(root)
        try:
            encoder = Encoder(root, threads=threads)
            embed = []
            for i in range(0, len(rows), 2048):
                if title_only:
                    chunk = [
                        dict(work=r["work"] + "-title", title=r["title"], keywords="", abstract="")
                        for r in rows[i : i + 2048]
                    ]
                else:
                    chunk = rows[i : i + 2048]
                embed.append(matrix(vectors, chunk, encoder))
            embedding = np.concatenate(embed)
            del embed
        finally:
            vectors.close()
        feature_spec = {"name": SPACE, "revision": REVISION}
    elif features == "lsa":
        x = TfidfVectorizer(
            stop_words="english", min_df=2, max_features=40000, ngram_range=(1, 2), sublinear_tf=True
        ).fit_transform(docs)
        n = min(96, x.shape[0] - 1, x.shape[1] - 1)
        if n < 2:
            raise ValueError("Insufficient vocabulary for latent semantic analysis")
        with threadpool_limits(limits=threads):
            embedding = normalize(TruncatedSVD(n_components=n, random_state=seed).fit_transform(x))
        feature_spec = {"name": "TF-IDF + truncated SVD", "components": n}
    else:
        raise ValueError("Unknown embedding method")

    if engine in ("bertopic", "bertopic-centroid"):
        from bertopic import BERTopic

        vectorizer = CountVectorizer(
            stop_words="english",
            min_df=1,
            ngram_range=(1, 2),
            max_features=60000,
            token_pattern=r"(?u)\b[a-zA-Z][\w-]{2,}\b",
        )
        if engine == "bertopic":
            from umap import UMAP
            from hdbscan import HDBSCAN

            reduction = UMAP(
                n_neighbors=min(15, len(rows) - 1),
                n_components=5,
                min_dist=0.0,
                metric="cosine",
                random_state=seed,
                n_jobs=1,
            )
            grouping = HDBSCAN(
                min_cluster_size=minimum,
                min_samples=min(10, minimum),
                metric="euclidean",
                cluster_selection_method="eom",
                core_dist_n_jobs=threads,
                prediction_data=False,
            )
        else:
            from bertopic.dimensionality import BaseDimensionalityReduction

            reduction = BaseDimensionalityReduction()
            grouping = MiniBatchKMeans(n_clusters=clusters, n_init=5, random_state=seed, batch_size=2048)
        model = BERTopic(
            umap_model=reduction,
            hdbscan_model=grouping,
            vectorizer_model=vectorizer,
            calculate_probabilities=False,
            min_topic_size=minimum,
            verbose=False,
        )
        with threadpool_limits(limits=threads):
            labels, _ = model.fit_transform(docs, embedding)
        words = {int(i): [w for w, _ in (model.get_topic(i) or []) if w] for i in set(labels)}
        software = version("bertopic")
    elif engine == "kmeans":
        with threadpool_limits(limits=threads):
            labels = MiniBatchKMeans(
                n_clusters=clusters, n_init=5, random_state=seed, batch_size=2048
            ).fit_predict(embedding)
        features_text = TfidfVectorizer(
            stop_words="english", min_df=2, ngram_range=(1, 2), max_features=50000
        )
        x = features_text.fit_transform(docs)
        terms = features_text.get_feature_names_out()
        words = {
            int(i): terms[np.asarray(x[labels == i].mean(0))[0].argsort()[::-1][:10]].tolist()
            for i in set(labels)
        }
        software = version("scikit-learn")
    else:
        raise ValueError("Unknown clustering method")
    indices = defaultdict(list)
    for i, label in enumerate(labels):
        indices[int(label)].append(i)
    counts = Counter(r["year"] for r in rows)
    topics = []
    for label, idx in sorted(indices.items(), key=lambda pair: -len(pair[1])):
        years = Counter(rows[i]["year"] for i in idx)
        center = embedding[idx].mean(0)
        best = np.argsort(-(embedding[idx] @ center))[:4] if label >= 0 else []
        topics.append(
            {
                "id": label,
                "noise": label < 0,
                "documents": len(idx),
                "terms": words[label] if label >= 0 else [],
                "years": {
                    str(y): {"count": years[y], "denominator": counts[y], "share": years[y] / counts[y]}
                    for y in sorted(counts)
                },
                "examples": [
                    {
                        "title": rows[idx[i]]["title"],
                        "work": rows[idx[i]]["work"],
                        "link": rows[idx[i]]["link"],
                    }
                    for i in best
                ],
            }
        )
    return {
        "engine": engine,
        "software": software,
        "features": feature_spec,
        "seed": seed,
        "minimum": minimum if engine == "bertopic" else None,
        "clusters": clusters if engine != "bertopic" else None,
        "title_only": title_only,
        "used": len(rows),
        "with_abstract": sum(bool(r["abstract"]) for r in rows),
        "noise_count": len(indices.get(-1, [])),
        "topics": topics,
        "document_digest": hashlib.sha256("\n".join(docs).encode()).hexdigest(),
        "assignments": {r["work"]: int(k) for r, k in zip(rows, labels, strict=True)},
    }


def export(result, target, *, lang="en"):
    """Export one assignment per document; do not duplicate metadata or embeddings."""
    target.mkdir(parents=True, exist_ok=True)
    data = dict(result)
    mapping = data.pop("assignments")
    save_json(target / "topics.json", data)
    save_json(target / "assignments.json", mapping)
    export_topics(data, target, lang=lang)
    lines = [
        "# Topic inventory",
        "",
        f"{data['used']:,} documents · {data['noise_count']:,} unassigned · {data['engine']}",
        "",
        "Shares use the selected corpus for each year. A change in venues or metadata can change them.",
        "",
        "| ID | Documents | Keywords | Yearly shares |",
        "|---:|---:|---|---|",
    ]
    for topic in data["topics"]:
        words = " · ".join(topic["terms"][:6]) or "Unassigned"
        shares = " · ".join(f"{y} {v['share']:.1%}" for y, v in topic["years"].items())
        lines.append(f"| {topic['id']} | {topic['documents']} | {words} | {shares} |")
    (target / "topics.md").write_text("\n".join(lines) + "\n", encoding="utf8")
