"""Hybrid retrieval over the KB: BM25 + kNN (k=20 each) → Reciprocal Rank Fusion (k=60) → cross-encoder rerank → top 5.

Every hit keeps its ticket_id (for citations) and its BM25 rank, vector rank and RRF score (for the UI).
"""
from functools import lru_cache

import config
from app.db import es
from common_es import KB_INDEX

FIELDS = ["ticket_id", "category", "plan_type", "resolution_code", "complaint_text", "resolution_text"]


@lru_cache
def embedder():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(config.EMBED_MODEL, device="cpu")


@lru_cache
def reranker():
    from sentence_transformers import CrossEncoder
    return CrossEncoder(config.RERANK_MODEL, device="cpu")


def warm_up() -> None:
    """Load both models at startup so the first request is not slow."""
    embedder().encode(["warm up"])
    reranker().predict([("warm up", "warm up")])


MODES = ("bm25", "vector", "hybrid", "hybrid_rerank")


def search(query: str, category: str | None = None, k: int = config.TOP_K, mode: str = "hybrid_rerank") -> list[dict]:
    """`mode` exists for the eval's ablation; the API always uses hybrid_rerank."""
    flt = [{"term": {"category": category}}] if category else []
    n = config.RETRIEVE_K
    bm25 = es().search(index=KB_INDEX, size=n, source=FIELDS,
                       query={"bool": {"must": [{"match": {"text": query}}], "filter": flt}})["hits"]["hits"]
    vec = embedder().encode([query], normalize_embeddings=True)[0].tolist()
    knn = es().search(index=KB_INDEX, size=n, source=FIELDS,
                      knn={"field": "embedding", "query_vector": vec, "k": n, "num_candidates": 100, "filter": flt})["hits"]["hits"]

    docs: dict[str, dict] = {}
    for name, hits in (("bm25_rank", bm25), ("vector_rank", knn)):
        for rank, h in enumerate(hits, start=1):
            d = docs.setdefault(h["_id"], {**h["_source"], "bm25_rank": None, "vector_rank": None, "rrf_score": 0.0})
            d[name] = rank
            d["rrf_score"] += 1.0 / (config.RRF_K + rank)
    if mode in ("bm25", "vector"):
        key = f"{mode}_rank"
        return sorted((d for d in docs.values() if d[key]), key=lambda d: d[key])[:k]
    fused = sorted(docs.values(), key=lambda d: d["rrf_score"], reverse=True)[: n]
    if mode == "hybrid":
        return fused[:k]
    if not fused:
        return []
    scores = reranker().predict([(query, f"{d['complaint_text']} {d['resolution_text']}") for d in fused])
    for d, s in zip(fused, scores):
        d["rerank_score"] = round(float(s), 4)
        d["rrf_score"] = round(d["rrf_score"], 5)
    return sorted(fused, key=lambda d: d["rerank_score"], reverse=True)[:k]
