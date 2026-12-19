"""In-memory replay of AMFS ingestion and document-level retrieval."""

import hashlib
import json
import math
import re
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from copy import copy
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from random import Random

import numpy as np

from . import metrics
from .datasets import Dataset, load_builtin_corpus

# Production modules use backend-relative imports when launched by FastAPI.
BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import cskg
import evolution
import router
from ingestion import chunk_text
from core.contracts import Evidence
from core.merge import RRF_DENSE_WEIGHT, RRF_LEXICAL_WEIGHT, deduplicate, fuse_evidence_lists

ABSTAIN_BELOW = 0.20
MMR_LAMBDA = 0.70
RRF_K = 60
MIN_BRANCH_DEPTH = 80
PRESETS = {"naive_dense": "exhaustive_dense", "adaptive_cskg_rrf": "gas2_cskg_rrf + deduplication"}
RRF_MODES = ("gas2_cskg_rrf", "gas2_cskg_rrf_mmr", "adaptive_cskg_rrf")
SCALE_MODES = ("exhaustive_dense", "gas2_centroid_only", "gas2_plus_cskg", "gas2_cskg_rrf")


def tokens(text):
    return re.findall(r"\w+", text.casefold())


@lru_cache(maxsize=8192)
def projection(term):
    digest = hashlib.blake2b(term.encode(), digest_size=8, key=b"amfs-4").digest()
    rng = np.random.default_rng(int.from_bytes(digest, "little"))
    return rng.standard_normal(384, dtype=np.float32)


def deterministic_embeddings(texts):
    vectors = []
    for text in texts:
        words = tokens(text) or ["<empty>"]
        vector = np.zeros(384)
        for i, word in enumerate(words):
            vector += projection(word)
            if i:
                vector += 0.4 * projection(words[i - 1] + " " + word)
        vectors.append(router.normalize_resultant(vector))
    return np.asarray(vectors)


def get_encoder(name):
    if name == "deterministic":
        return deterministic_embeddings
    if name != "real":
        raise ValueError(f"Unknown embedder: {name}")
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer("all-MiniLM-L6-v2", local_files_only=True, device="cpu")

    def encode(texts):
        return model.encode(texts, normalize_embeddings=True, show_progress_bar=False)

    return encode


def fingerprint_module(encode):
    # Bind only this evaluation's encoder, leaving the server's sfe module intact.
    spec = spec_from_file_location("eval_sfe", BACKEND / "sfe.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    module.generate_embeddings = encode
    return module


@dataclass
class Shard:
    members: list = field(default_factory=list)
    total: np.ndarray = field(default_factory=lambda: np.zeros(384))
    centroid: np.ndarray = field(default_factory=lambda: np.zeros(384))
    stats: tuple = (0, 0.0, 0.0)

    def append(self, index, vector):
        if self.members and self.total.any():
            self.stats = router.update_welford(*self.stats, float(vector @ self.centroid))
        self.members.append(index)
        self.total = router.add_to_resultant(self.total, vector)
        self.centroid = router.normalize_resultant(self.total)


def choose_shard(shards, vector, threshold):
    candidates = []
    for index, shard in enumerate(shards):
        count, mean, m2 = shard.stats
        candidates.append(dict(id=index, similarity=float(vector @ shard.centroid),
                               simCount=count, simMean=mean, simM2=m2))
    candidates.sort(key=lambda row: -row["similarity"])
    if threshold is None:
        match = router.select_best_candidate_shard(candidates[:5])
        if match:
            return match["id"]
    elif candidates and candidates[0]["similarity"] >= threshold:
        return candidates[0]["id"]
    return len(shards)


def try_split(shards, index, vectors):
    shard = shards[index]
    count = len(shard.members)
    if count < evolution.SPLIT_MIN_DOCS:
        return False
    if router.compute_resultant_cohesion(shard.total, count) >= evolution.SPLIT_COHESION_THRESHOLD:
        return False

    labels, left, right = evolution.run_spherical_two_means(vectors[shard.members])
    groups = [[], []]
    for member, label in zip(shard.members, labels):
        groups[label].append(member)
    groups.sort(key=len, reverse=True)
    if len(groups[1]) < evolution.MIN_CLUSTER_SIZE or left @ right >= evolution.MAX_CHILD_SIMILARITY:
        return False
    shards[index] = Shard(groups[0], *evolution.member_state(vectors[groups[0]]))
    shards.append(Shard(groups[1], *evolution.member_state(vectors[groups[1]])))
    return True


def partition(vectors, threshold=None):
    shards = []
    splits = 0
    for i, vector in enumerate(vectors):
        index = choose_shard(shards, vector, threshold)
        if index == len(shards):
            shards.append(Shard())
        shards[index].append(i, vector)
        splits += int(try_split(shards, index, vectors))
    return shards, splits


class GraphSnapshot:
    """Supply the two read sets used by production CSKG, consuming its returned edges."""

    def __init__(self, shards, entities):
        self.nodes = []
        self.entities = []
        for i, shard in enumerate(shards):
            self.nodes.append(dict(id=i, title=str(i), centroid_text=evolution.vec_to_pg(shard.centroid)))
            names = set()
            for member in shard.members:
                names.update(entities[member])
            for name in sorted(names):
                self.entities.append(dict(shard_id=i, entity=name))

    def execute(self, sql, params=None):
        if "FROM knowledge_shards" in sql:
            self.rows = self.nodes
        elif "FROM shard_entities" in sql:
            self.rows = self.entities
        elif sql.lstrip().startswith("SELECT"):
            raise ValueError("Unexpected graph read")

    def fetchall(self):
        return self.rows


def graph_edges(shards, entities):
    snapshot = GraphSnapshot(shards, entities)
    graph = defaultdict(list)
    for i in range(len(shards)):
        for edge in cskg.update_cskg_edges_for_shard(snapshot, i):
            if edge["weight"] >= cskg.MIN_EDGE_WEIGHT_FOR_HOP:
                graph[i].append((edge["weight"], edge["target_shard_id"]))
    return graph


def route(
    vector: np.ndarray, centroids: np.ndarray, graph: dict[int, list[tuple[float, int]]] | None,
    *, top_k: int | None = None,
) -> list[int]:
    limit = router.compute_adaptive_shard_k(len(centroids)) if top_k is None else top_k
    if limit <= 0:
        return []
    scores = centroids @ vector
    nearest = np.argsort(-scores, kind="stable")[:limit]
    seeds = []
    for index in nearest:
        if top_k is not None or not seeds or round(float(scores[index]), 4) >= 0.20:
            seeds.append(int(index))
    if graph is None:
        return seeds
    weights = {}
    for seed in seeds:
        for weight, neighbor in graph[seed]:
            if neighbor not in seeds:
                weights[neighbor] = max(weight, weights.get(neighbor, 0))
    return seeds + sorted(weights, key=lambda i: (-weights[i], i))[:2]


class BM25:
    k1 = 1.5
    b = 0.75

    def __init__(self, texts: Sequence[str], chunk_ids: Sequence[range]) -> None:
        self.counts: dict[int, Counter[str]] = {}
        frequency: Counter[str] = Counter()
        lengths: dict[int, int] = {}
        for group in chunk_ids:
            for i in group:
                counts = Counter(tokens(texts[i]))
                self.counts[i] = counts
                frequency.update(counts.keys())
                lengths[i] = counts.total()
        n = len(lengths)
        average = sum(lengths.values()) / max(n, 1) or 1.0
        self.norm = {i: self.k1 * (1 - self.b + self.b * size / average) for i, size in lengths.items()}
        self.idf = {term: math.log1p((n - df + 0.5) / (df + 0.5)) for term, df in frequency.items()}

    def score(self, chunk_id: int, terms: Sequence[str]) -> float:
        counts = self.counts[chunk_id]
        norm = self.norm[chunk_id]
        score = 0.0
        for term in terms:
            tf = counts.get(term, 0)
            if tf:
                score += self.idf[term] * tf * (self.k1 + 1) / (tf + norm)
        return score


class Corpus:
    def __init__(self, documents, queries, encode):
        sfe = fingerprint_module(encode)
        self.documents = documents
        self.entities = []
        self.chunk_ids = []
        self.owners = []
        texts, fingerprints = [], []
        for doc in documents:
            result = sfe.compute_semantic_fingerprint(doc.title, "txt", doc.text)
            fingerprints.append(router.canonical_document_vector(result["vector"]))
            self.entities.append(result["entities"])
            chunks = chunk_text(doc.text)
            self.chunk_ids.append(range(len(texts), len(texts) + len(chunks)))
            texts.extend(chunks)
            self.owners.extend([doc.id] * len(chunks))
        self.fingerprints = np.asarray(fingerprints)
        self.texts = texts
        self.chunks = np.asarray(encode(texts))
        self.bm25 = BM25(texts, self.chunk_ids)
        self.queries = []
        for query in queries:
            vector = np.asarray(sfe.compute_query_fingerprint(query.text))
            self.queries.append((query, vector, tuple(dict.fromkeys(tokens(query.text)))))

    def chunk_means(self):
        vectors = []
        for ids in self.chunk_ids:
            vectors.append(router.normalize_resultant(self.chunks[ids].mean(axis=0)))
        return np.asarray(vectors)


def fuse_chunks(corpus, dense, lexical, depth, *, dedup: bool = False):
    dense_ids = sorted(dense, key=lambda i: (-dense[i], i))[:depth]
    matches = [i for i in lexical if lexical[i] > 0]
    lexical_ids = sorted(matches, key=lambda i: (-lexical[i], i))[:depth]
    evidence = {}
    for i in dict.fromkeys(dense_ids + lexical_ids):
        evidence[i] = Evidence(
            evidence_id=str(i), chunk_id=str(i), document_id=corpus.owners[i],
            title_or_url=corpus.owners[i], source_url=None, dia_level="L0",
            content=corpus.texts[i], score=dense[i],
        )
    groups = [[evidence[i] for i in dense_ids], [evidence[i] for i in lexical_ids]]
    fused = fuse_evidence_lists(groups, rrf_k=RRF_K, weights=(RRF_DENSE_WEIGHT, RRF_LEXICAL_WEIGHT))
    if dedup:
        fused = deduplicate(fused)
    return {int(item.chunk_id): item.calibrated_score for item in fused}


def diversify(ids, vectors, relevance, weight=MMR_LAMBDA):
    """Greedy MMR on the best chunk per document, with stable rank tie breaks."""
    if len(ids) < 2:
        return ids
    matrix = vectors[ids]
    scores = weight * np.array([relevance[i] for i in ids]) / relevance[ids[0]]
    selected = [ids[0]]
    scores[0] = -np.inf
    redundancy = matrix @ matrix[0]
    while len(selected) < len(ids):
        index = int(np.argmax(scores - (1 - weight) * redundancy))
        selected.append(ids[index])
        scores[index] = -np.inf
        redundancy = np.maximum(redundancy, matrix @ matrix[index])
    return selected


def rank_candidates(corpus, ids, vector, terms, mode, depth):
    dense = dict(zip(ids, (corpus.chunks[ids] @ vector).tolist()))
    if mode == "exhaustive_dense":
        scores = dense
    else:
        lexical = {i: corpus.bm25.score(i, terms) for i in ids}
        if mode in RRF_MODES:
            scores = fuse_chunks(corpus, dense, lexical, depth, dedup=mode == "adaptive_cskg_rrf")
        else:
            peak = max(lexical.values(), default=0.0) or 1.0
            scores = {i: 0.75 * dense[i] + 0.25 * lexical[i] / peak for i in ids}

    best = {}
    for i in scores:
        owner = corpus.owners[i]
        if owner not in best or scores[i] > scores[best[owner]]:
            best[owner] = i
    if mode in RRF_MODES:
        ranked = list(best.values())
    else:
        ranked = sorted(best.values(), key=lambda i: (-scores[i], corpus.owners[i]))
    if mode == "gas2_cskg_rrf_mmr":
        ranked = diversify(ranked, corpus.chunks, scores)
    # RRF ranks alone offer no absolute confidence signal.
    confidence = dense[ranked[0]] if ranked else -1.0
    return [corpus.owners[i] for i in ranked], confidence


def rank_documents(corpus, ids, vector, terms, hybrid):
    mode = "exhaustive_hybrid" if hybrid else "exhaustive_dense"
    return rank_candidates(corpus, ids, vector, terms, mode, len(ids))[0]


class Index:
    def __init__(self, corpus, vectors, threshold=None):
        self.corpus = corpus
        shards, self.splits = partition(vectors, threshold)
        self.centroids = np.stack([shard.centroid for shard in shards])
        self.graph = graph_edges(shards, corpus.entities)
        self.postings = {}
        labels = [None] * len(vectors)
        for i, shard in enumerate(shards):
            self.postings[i] = []
            for member in shard.members:
                labels[member] = i
                self.postings[i].extend(corpus.chunk_ids[member])
        self.counts = {i: len(ids) for i, ids in self.postings.items()}
        self.labels = labels

    @property
    def ari(self) -> float | None:
        domains = [doc.domain for doc in self.corpus.documents]
        if not all(domains) or len(set(domains)) < 2:
            return None
        return metrics.adjusted_rand_index(domains, self.labels)

    def measure(self, mode: str, cutoffs: Sequence[int] = (), *, sweep_scores: bool = False) -> dict:
        samples, rankings = [], []
        positive_scores, negative_scores = [], []
        shard_hits = 0
        savings = defaultdict(float)
        # Keep candidate depth fixed across cutoffs so the sweep measures prefixes.
        depth = max((MIN_BRANCH_DEPTH, *cutoffs))
        for query, vector, terms in self.corpus.queries:
            start = time.perf_counter_ns()
            if mode.startswith("exhaustive"):
                selected = list(self.postings)
            else:
                graph = None if mode == "gas2_centroid_only" else self.graph
                selected = route(vector, self.centroids, graph)
            ids = []
            for shard_id in selected:
                ids.extend(self.postings[shard_id])
            ranked, confidence = rank_candidates(self.corpus, ids, vector, terms, mode, depth)
            samples.append((time.perf_counter_ns() - start) / 1e6)

            if query.answerable:
                rankings.append((ranked, query.relevant_doc_ids))
                positive_scores.append(confidence)
                relevant = set(query.relevant_doc_ids)
                shard_hits += any(self.corpus.owners[i] in relevant for i in ids)
            else:
                negative_scores.append(confidence)
            for key, value in metrics.reduction_percentages(self.counts, selected).items():
                savings[key] += value

        sweep = metrics.top_k_metrics(rankings, sorted({5, 10, *cutoffs}))
        count = len(rankings)
        result = {key: value / len(samples) for key, value in savings.items()}
        result.update(
            recall_at_5=sweep["5"]["recall"], recall_at_10=sweep["10"]["recall"],
            ndcg_at_10=sweep["10"]["ndcg"],
            mrr=sum(metrics.mrr(*pair) for pair in rankings) / count if count else None,
            shard_recall=shard_hits / count if count else None,
            ari=self.ari, shard_count=len(self.postings), splits_triggered=self.splits,
            top_k_sweep={str(k): sweep[str(k)] for k in cutoffs},
        )
        result.update(metrics.abstention_metrics(positive_scores, negative_scores, ABSTAIN_BELOW))
        if sweep_scores:
            result["abstention_sweep"] = metrics.abstention_sweep(positive_scores, negative_scores)
        for key, value in metrics.latency_percentiles(samples).items():
            result[f"latency_{key}_ms"] = value
        return result


def dataset_digest(documents, queries):
    digest = hashlib.sha256()
    for records in (documents, queries):
        for record in records:
            line = json.dumps(vars(record), sort_keys=True, ensure_ascii=False)
            digest.update((line + "\n").encode())
    return digest.hexdigest()


def run_scale_sweep(corpus: Corpus, sizes: Sequence[int], seed: int = 42,
                    cutoffs: Sequence[int] = ()) -> list[dict]:
    """Use nested samples, fixed queries and shared, immutable embedding arrays."""
    if not sizes or min(sizes) < 1:
        raise ValueError("Scale sizes must be positive")
    points = sorted({min(size, len(corpus.documents)) for size in sizes})
    rng = Random(seed)
    candidates = corpus.queries.copy()
    rng.shuffle(candidates)
    required: set[str] = set()
    cohort = []
    for row in candidates:
        gold = row[0].relevant_doc_ids
        if len(required.union(gold)) <= points[0]:
            required.update(gold)
            cohort.append(row)
    if not required and any(q.answerable for q, _, _ in candidates):
        raise ValueError("Increase the smallest scale size to fit a complete gold set")
    order = list(range(len(corpus.documents)))
    rng.shuffle(order)
    order.sort(key=lambda i: corpus.documents[i].id not in required)
    rows = []
    for size in points:
        positions = sorted(order[:size])
        subset = copy(corpus)
        subset.queries = cohort
        subset.documents = [corpus.documents[i] for i in positions]
        subset.entities = [corpus.entities[i] for i in positions]
        subset.chunk_ids = [corpus.chunk_ids[i] for i in positions]
        subset.fingerprints = corpus.fingerprints[positions]
        start = time.perf_counter_ns()
        subset.bm25 = BM25(subset.texts, subset.chunk_ids)
        index = Index(subset, subset.fingerprints)
        elapsed = (time.perf_counter_ns() - start) / 1e6
        rows.append({
            "documents": size, "chunks": sum(index.counts.values()), "queries": len(cohort),
            "index_build_ms": elapsed, "shard_count": len(index.postings),
            "splits_triggered": index.splits,
            "results": {mode: index.measure(mode, cutoffs) for mode in SCALE_MODES},
        })
    return rows


def run_evaluation(
    embedder: str = "deterministic", dataset: Dataset | None = None, top_k_sweep: Sequence[int] = (),
    *, abstention_sweep: bool = False, scale_sweep: Sequence[int] = (), seed: int = 42,
) -> dict:
    cutoffs = tuple(dict.fromkeys(top_k_sweep))
    if any(type(k) is not int or k <= 0 for k in cutoffs):
        raise ValueError("K must be a positive integer")
    documents, queries = dataset if dataset is not None else load_builtin_corpus()
    corpus = Corpus(documents, queries, get_encoder(embedder))
    base = Index(corpus, corpus.fingerprints)
    results = {}
    operating_points = {}
    for mode in (
        "exhaustive_dense", "exhaustive_hybrid", "gas2_centroid_only", "gas2_plus_cskg",
        *RRF_MODES,
    ):
        results[mode] = base.measure(mode, cutoffs, sweep_scores=abstention_sweep)
        if abstention_sweep:
            operating_points[mode] = results[mode].pop("abstention_sweep")
    results["naive_dense"] = results["exhaustive_dense"]
    reference = results["gas2_plus_cskg"]
    results["fingerprint_ablation"] = {
        "sf": reference,
        "chunk_mean": Index(corpus, corpus.chunk_means()).measure("gas2_plus_cskg", cutoffs),
    }
    results["threshold_ablation"] = {"adaptive": reference}
    for threshold in (0.42, 0.60):
        index = Index(corpus, corpus.fingerprints, threshold)
        results["threshold_ablation"][f"fixed_{threshold:.2f}"] = index.measure("gas2_plus_cskg", cutoffs)
    report = {
        "embedder": embedder,
        "model": "all-MiniLM-L6-v2" if embedder == "real" else "blake2b-amfs-4-unigram-bigram",
        "dataset_sha256": dataset_digest(documents, queries),
        "documents": len(documents), "queries": len(queries),
        "unanswerable_queries": sum(not query.answerable for query in queries),
        "abstain_below_cosine": ABSTAIN_BELOW, "mmr_lambda": MMR_LAMBDA,
        "rrf_k": RRF_K, "branch_depth": max((MIN_BRANCH_DEPTH, *cutoffs)),
        "preset_mapping": PRESETS, "top_k_sweep": list(cutoffs),
        "chunks": len(corpus.chunks), "results": results,
        "lexical": "in-memory Okapi BM25 (k1=1.5, b=0.75)",
    }
    if abstention_sweep:
        report["abstention_sweep"] = operating_points
    if scale_sweep:
        report["scale_sweep"] = run_scale_sweep(corpus, scale_sweep, seed, cutoffs)
    return report
