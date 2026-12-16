"""Shared BM25 and BGE passage retrieval for concepts and domain types."""

import hashlib
import math
import os
import re
import tempfile
import unicodedata
import urllib.request
from collections import Counter, OrderedDict
from functools import lru_cache
from pathlib import Path
from threading import Lock

import numpy as np

from .documents import ROOT


REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
MODEL_FILES = {
    "onnx/model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
}
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："


class Encoder:
    def __init__(self, directory: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        directory.mkdir(exist_ok=True, parents=True)
        for name, checksum in MODEL_FILES.items():
            path = directory / Path(name).name
            if not path.exists():
                url = f"https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{REVISION}/{name}"
                with urllib.request.urlopen(url, timeout=90) as response:
                    data = response.read()
                if hashlib.sha256(data).hexdigest() != checksum:
                    raise ValueError(f"下载文件校验失败 {name}")
                with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
                    tmp.write(data)
                staging = Path(tmp.name)
                try:
                    staging.replace(path)
                finally:
                    staging.unlink(missing_ok=True)
            elif hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
                raise ValueError(f"本地模型校验失败 {path}")
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.model = ort.InferenceSession(
            str(directory / "model_quantized.onnx"),
            options,
            providers=["CPUExecutionProvider"],
        )
        self.cache = OrderedDict()

    def vectors(self, texts):
        unique = dict.fromkeys(texts)
        vectors = {t: self.cache[t] for t in unique if t in self.cache}
        missing = [t for t in unique if t not in vectors]
        for start in range(0, len(missing), 16):
            batch = missing[start : start + 16]
            encodings = self.tokenizer.encode_batch(batch)
            attrs = {
                "input_ids": "ids",
                "attention_mask": "attention_mask",
                "token_type_ids": "type_ids",
            }
            inputs = {
                node.name: np.asarray(
                    [getattr(e, attrs[node.name]) for e in encodings], dtype=np.int64
                )
                for node in self.model.get_inputs()
            }
            cls = self.model.run(["last_hidden_state"], inputs)[0][:, 0, :]
            cls = cls / np.linalg.norm(cls, axis=1, keepdims=True)
            vectors.update(zip(batch, cls))
        for t in unique:
            self.cache[t] = vectors[t]
            self.cache.move_to_end(t)
        while len(self.cache) > 2048:
            self.cache.popitem(last=False)
        return np.stack([vectors[t] for t in texts])


def tokens(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    for part in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", normalized):
        if "\u3400" <= part[0] <= "\u9fff":
            yield from part
            yield from (part[i : i + 2] for i in range(len(part) - 1))
        else:
            yield part


def passages(record):
    forms = record["forms"]
    fields = [
        record["name"],
        record.get("en"),
        *(f["text"] for f in forms),
        record["type"],
        record["definition"],
    ]
    yield "词条", "；".join(filter(None, fields))
    for owner, evidence in [(record["name"], record.get("evidence", []))] + [
        (f["text"], f.get("evidence", [])) for f in forms
    ]:
        for ev in evidence:
            if ev.get("text"):
                yield ev.get("location") or ev["kind"], f"{owner}。{ev['text']}"


def best_concepts(rows, scores, positive_only=False):
    best = {}
    for (cid, location, _), score in zip(rows, scores):
        if positive_only and score <= 0:
            continue
        if cid not in best or score > best[cid]["score"]:
            best[cid] = {"id": cid, "score": float(score), "passage": location}
    return sorted(best.values(), key=lambda r: (-r["score"], r["id"]))[:5]


def retrieve(records, src, encoder):
    rows = [
        (cid, loc, text)
        for cid in sorted(records)
        for loc, text in passages(records[cid])
    ]
    text_window = src["text"][max(0, src["start"] - 32) : src["end"] + 32]
    return rank_passages(rows, src["term"], text_window, encoder)


def rank_passages(rows, query, context, encoder, limit=3):
    if not rows:
        return {"bm25": [], "cosine": [], "rrf": []}
    texts = [text for _, _, text in rows]
    docs = [Counter(tokens(text)) for text in texts]
    lengths = [sum(doc.values()) for doc in docs]
    avg = max(1, sum(lengths) / len(rows))
    frequencies = Counter(token for doc in docs for token in doc)
    weights = {
        t: math.log1p((len(rows) - frequencies[t] + 0.5) / (frequencies[t] + 0.5))
        for t in set(tokens(query))
    }
    lexical_scores = [
        sum(
            w * doc[t] * 2.2 / (doc[t] + 1.2 * (0.25 + 0.75 * length / avg))
            for t, w in weights.items()
        )
        for doc, length in zip(docs, lengths)
    ]
    bm25 = best_concepts(rows, lexical_scores, positive_only=True)
    term = QUERY_PREFIX + query
    term_vec, context_vec = encoder.vectors([term, f"{term}。{context}"])
    vecs = encoder.vectors(texts)
    cosine = best_concepts(rows, 0.7 * (vecs @ term_vec) + 0.3 * (vecs @ context_vec))
    fusion = Counter()
    for ranking in (bm25, cosine):
        for rank, item in enumerate(ranking, 1):
            fusion[item["id"]] += 1 / (60 + rank)
    rrf = [
        {"id": cid, "score": score}
        for cid, score in sorted(fusion.items(), key=lambda p: (-p[1], p[0]))[:limit]
    ]
    return {"bm25": bm25, "cosine": cosine, "rrf": rrf}


_encoding_lock = Lock()
_encoder = lru_cache(maxsize=1)(Encoder)


def local_encoder():
    model_dir = Path(
        os.getenv(
            "WORKBENCH_EMBEDDING_DIR", ROOT / ".workbench/models/bge-small-zh-v1.5"
        )
    )
    return _encoder(model_dir)


def hybrid_search(records, src):
    if not records:
        return {"bm25": [], "cosine": [], "rrf": []}
    with _encoding_lock:
        return retrieve(records, src, local_encoder())


def search_types(rows, query, context):
    with _encoding_lock:
        return rank_passages(rows, query, context, local_encoder(), limit=5)
