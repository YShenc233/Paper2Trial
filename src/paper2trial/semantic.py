"""Optional local sentence embeddings shared by retrieval and BERTopic."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sqlite3

from .fetch import checksum, download

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
FILES = {
    "onnx/model_quint8_avx2.onnx": "b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21",
    "tokenizer.json": "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
}
SPACE = "minilm-u8-128-v1"


def encoder_files(root: Path, fetch=False):
    folder = root / "encoders" / "minilm"
    for name, digest in FILES.items():
        dest = folder / Path(name).name
        if fetch:
            download(
                f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{name}",
                dest,
                expected=digest,
                max_bytes=41_000_000,
            )
        if not dest.exists() or checksum(dest) != digest:
            raise ValueError(f"Missing or altered {name}. Run embed with --fetch-model.")
    return folder


class Encoder:
    """Pinned ONNX graph, no remote code, mask-aware mean pooling on CPU."""

    def __init__(self, root: Path, *, fetch=False, threads=4):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        if not 1 <= threads <= 64:
            raise ValueError("Invalid CPU thread count")
        folder = encoder_files(root, fetch)
        options = ort.SessionOptions()
        options.intra_op_num_threads = int(threads)
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            str(folder / "model_quint8_avx2.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=128)
        self.tokenizer.enable_padding(length=None, pad_id=0, pad_token="[PAD]")

    def encode(self, docs, batch=64):
        import numpy as np

        if not docs or not 1 <= batch <= 512:
            raise ValueError("Supply non-empty text and a positive batch size")
        order = sorted(range(len(docs)), key=lambda i: len(docs[i]))
        out = np.empty((len(docs), 384), dtype=np.float32)
        for start in range(0, len(order), batch):
            idx = order[start : start + batch]
            rows = self.tokenizer.encode_batch([docs[i] for i in idx])
            ids = np.array([r.ids for r in rows], dtype=np.int64)
            mask = np.array([r.attention_mask for r in rows], dtype=np.int64)
            (states,) = self.session.run(
                None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
            )
            pooled = np.einsum("ijk,ij->ik", states, mask.astype(np.float32))
            pooled /= mask.sum(1, keepdims=True).clip(min=1)
            out[idx] = pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)
        if not np.isfinite(out).all():
            raise ValueError("Nonfinite embeddings")
        return out


def vector_store(root: Path):
    db = sqlite3.connect(root / "vectors.sqlite3", timeout=120)
    db.execute("""CREATE TABLE IF NOT EXISTS vectors (
       space TEXT NOT NULL, work TEXT NOT NULL, fingerprint TEXT NOT NULL, vector BLOB NOT NULL,
       PRIMARY KEY(space,work)) WITHOUT ROWID""")
    return db


def document(row):
    return ". ".join(v for v in (row["title"], row["keywords"], row["abstract"][:2500]) if v)


def fingerprint(text):
    return hashlib.sha256((SPACE + "\n" + text).encode()).hexdigest()[:32]


def matrix(vectors, rows, encoder=None):
    """Return one row per current document, refusing stale text or missing embeddings."""
    import numpy as np

    if not rows:
        return np.empty((0, 384), dtype="f4")
    out = np.empty((len(rows), 384), dtype="f4")
    missing = []
    for i, row in enumerate(rows):
        text = document(row)
        digest = fingerprint(text)
        hit = vectors.execute(
            "SELECT fingerprint, vector FROM vectors WHERE space=? AND work=?", (SPACE, row["work"])
        ).fetchone()
        if hit is not None and hit[0] == digest and len(hit[1]) == 768:
            out[i] = np.frombuffer(hit[1], dtype="<f2")
        else:
            missing.append((i, row["work"], digest, text))
    if missing:
        if encoder is None:
            raise ValueError("Vector index missing or stale. Refresh embeddings for the selected scope.")
        computed = encoder.encode([rec[3] for rec in missing]).astype("<f2")
        with vectors:
            for (i, key, digest, _), vector in zip(missing, computed, strict=True):
                vectors.execute(
                    "INSERT OR REPLACE INTO vectors VALUES(?,?,?,?)", (SPACE, key, digest, vector.tobytes())
                )
                out[i] = vector
    return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-12)


def batches(db, *, code_only=False, size=2048, venues=(), years=(), works=None):
    from .programs import restrict

    conditions = ["status IN ('accepted','indexed','journal')", "doi_count<=1"]
    values = []
    if code_only:
        conditions.append("EXISTS(SELECT 1 FROM links l WHERE l.work=w.work)")
    for key, subset in (("venue", venues), ("year", years)):
        if subset:
            conditions.append(key + " IN (" + ",".join("?" * len(subset)) + ")")
            values.extend(subset)
    restrict(conditions, values, works)
    previous = ""
    while True:
        # Release the library read lock between batches. The vector store is a
        # separate cache keyed on both the paper and its source text.
        items = db.execute(
            "SELECT * FROM works w WHERE "
            + " AND ".join(conditions)
            + " AND w.work>? ORDER BY w.work LIMIT ?",
            [*values, previous, size],
        ).fetchall()
        if not items:
            return
        previous = items[-1]["work"]
        yield items


def embed(db, root, *, fetch=False, threads=4, progress=None, **filters):
    encoder = Encoder(root, fetch=fetch, threads=threads)
    store = vector_store(root)
    total = 0
    try:
        for rows in batches(db, **filters):
            matrix(store, rows, encoder)
            total += len(rows)
            if progress:
                progress(total, store.total_changes)
        return {"scope": total, "updated": store.total_changes, "space": SPACE, "revision": REVISION}
    finally:
        store.close()


def similar(db, root, prompts: list[str], *, limit=50, code="linked", threads=4, **filters):
    """Take nearest neighbours per question; each hit includes its winning prompt."""
    import numpy as np
    from .rank import code_options

    if not prompts or not 1 <= limit <= 5000 or code not in ("any", "linked", "licensed", "checked"):
        raise ValueError("Check prompts, result limit or code filter")
    query = Encoder(root, threads=threads).encode(prompts)
    store = vector_store(root)
    results = []
    examined = 0
    try:
        for rows in batches(db, code_only=code != "any", **filters):
            embedded = matrix(store, rows)
            sims = embedded @ query.T
            vals = sims.max(1)
            examined += len(rows)
            local = []
            for i in np.argsort(-vals, kind="stable"):
                row = rows[i]
                options = code_options(db, row["work"])
                if code == "licensed":
                    options = [x for x in options if x["recognized"]]
                if code == "checked":
                    options = [x for x in options if x["state"] == "available"]
                if code != "any" and not options:
                    continue
                res = {k: row[k] for k in ("work", "title", "year", "status", "venue", "doi", "link")}
                res.update(
                    similarity=float(vals[i]), prompt=prompts[int(sims[i].argmax())], repositories=options
                )
                local.append(res)
                if len(local) >= limit:
                    break
            results = sorted(results + local, key=lambda x: (-x["similarity"], x["work"]))[:limit]
        return {"space": SPACE, "prompts": prompts, "examined": examined, "code": code, "items": results}
    finally:
        store.close()


def hybrid(
    db,
    root,
    task,
    prompts,
    *,
    code="linked",
    limit=100,
    pool=250,
    threads=4,
    venues=(),
    years=(),
    per_question=0,
    works=None,
):
    """Fuse lexical and semantic ranks. Preserve the best leads per question."""
    import numpy as np
    from .rank import classify, code_options, rank
    from .sources import norm, web_url

    if (
        not 1 <= len(prompts) <= 32
        or len(set(prompts)) != len(prompts)
        or not all(p.strip() for p in prompts)
    ):
        raise ValueError("Supply one to 32 distinct questions")
    if not 1 <= limit <= pool <= 5000 or per_question < 0 or per_question * len(prompts) > limit:
        raise ValueError("Invalid retrieval or diversity budget")

    def options(key):
        items = code_options(db, key)
        if code == "licensed":
            return [r for r in items if r["recognized"]]
        if code == "checked":
            return [r for r in items if r["state"] == "available"]
        return items

    questions = Encoder(root, threads=threads).encode(prompts)
    exact = rank(db, task, code=code, limit=pool, venues=venues, years=years, works=works)
    seen = {x["work"]: x for x in exact["items"] if not x["doi_count"] > 1}
    lexical = {key: i + 1 for i, key in enumerate(seen)}
    heads = [[] for _ in prompts]
    store = vector_store(root)
    examined = 0
    try:
        for rows in batches(db, code_only=code != "any", venues=venues, years=years, works=works):
            scores = matrix(store, rows) @ questions.T
            examined += len(rows)
            for idx, row in enumerate(rows):
                if task.block:
                    blob = " " + norm(document(row)) + " "
                    if any(" " + norm(t) + " " in blob for t in task.block):
                        scores[idx, :] = -np.inf
                if code in ("checked", "licensed") and not options(row["work"]):
                    scores[idx, :] = -np.inf
            for j, head in enumerate(heads):
                order = np.argsort(-scores[:, j], kind="stable")[:pool]
                head.extend(
                    (float(scores[i, j]), rows[i]["work"]) for i in order if np.isfinite(scores[i, j])
                )
                head.sort(key=lambda x: (-x[0], x[1]))
                del head[pool:]
    finally:
        store.close()
    for j, head in enumerate(heads):
        for i, (similarity, key) in enumerate(head, 1):
            if key not in seen:
                row = db.execute("SELECT * FROM works WHERE work=?", (key,)).fetchone()
                if row is None:
                    raise ValueError("Library changed during retrieval")
                item = classify(row, task) or dict(
                    lane="neighbor", components={}, anchors=[], signals=[], methods={}, penalties=[]
                )
                item.update(
                    {
                        k: row[k]
                        for k in (
                            "work",
                            "title",
                            "venue",
                            "year",
                            "status",
                            "doi",
                            "evidence_count",
                            "doi_count",
                        )
                    }
                )
                item["link"] = web_url(row["link"])
                item.update(abstract_available=bool(row["abstract"]), repositories=options(key))
                seen[key] = item
            seen[key].setdefault("neighbors", []).append(
                dict(question=j + 1, rank=i, similarity=similarity)
            )
    for key, item in seen.items():
        neighbors = sorted(item.get("neighbors", []), key=lambda x: x["rank"])
        item["lexical_rank"] = lexical.get(key)
        item["lexical_score"] = item.pop("score", None)
        # Best semantic rank prevents a flood of paraphrases from dominating.
        lex = 1 / (60 + lexical[key]) if key in lexical else 0
        sem = 1 / (60 + neighbors[0]["rank"]) if neighbors else 0
        item["score"] = round(1000 * (lex + sem), 4)
        item["prompt"] = prompts[neighbors[0]["question"] - 1] if neighbors else ""
        item["neighbors"] = neighbors
    ordered = sorted(seen.values(), key=lambda x: (-x["score"], x["work"]))
    selected = {key for head in heads for _, key in head[:per_question]}
    for row in ordered:
        if len(selected) >= limit:
            break
        selected.add(row["work"])
    return {
        "task": task.title,
        "space": SPACE,
        "prompts": prompts,
        "examined": examined,
        "code": code,
        "per_question": per_question,
        "pool": pool,
        "ranking": "1000 times reciprocal rank fusion, constant 60, best semantic rank",
        "items": [x for x in ordered if x["work"] in selected],
    }
