"""In-memory replay of AMFS ingestion and document-level retrieval."""

import hashlib
import json
import re
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import numpy as np

from . import metrics
from .datasets import load_builtin_corpus

# Production modules use backend-relative imports when launched by FastAPI.
BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import cskg
import evolution
import router
from ingestion import chunk_text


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


def route(vector, centroids, graph):
    scores = centroids @ vector
    nearest = np.argsort(-scores, kind="stable")[:2]
    seeds = [int(nearest[0])]
    if len(nearest) > 1 and round(float(scores[nearest[1]]), 4) >= 0.20:
        seeds.append(int(nearest[1]))
    if graph is None:
        return seeds
    weights = {}
    for seed in seeds:
        for weight, neighbor in graph[seed]:
            if neighbor not in seeds:
                weights[neighbor] = max(weight, weights.get(neighbor, 0))
    return seeds + sorted(weights, key=lambda i: (-weights[i], i))[:2]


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
        self.chunks = np.asarray(encode(texts))
        self.terms = [set(tokens(text)) for text in texts]
        self.queries = []
        for query in queries:
            vector = np.asarray(sfe.compute_query_fingerprint(query.text))
            self.queries.append((query, vector, set(tokens(query.text))))

    def chunk_means(self):
        vectors = []
        for ids in self.chunk_ids:
            vectors.append(router.normalize_resultant(self.chunks[ids].mean(axis=0)))
        return np.asarray(vectors)


def rank_documents(corpus, ids, vector, terms, hybrid):
    scores = corpus.chunks[ids] @ vector
    best = {}
    for i, score in zip(ids, scores):
        if hybrid:
            lexical = len(terms & corpus.terms[i]) / max(1, len(terms))
            score = 0.75 * score + 0.25 * lexical
        doc_id = corpus.owners[i]
        best[doc_id] = max(best.get(doc_id, -np.inf), score)
    return sorted(best, key=lambda key: (-best[key], key))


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
        domains = [doc.domain for doc in corpus.documents]
        self.ari = metrics.adjusted_rand_index(domains, labels) if all(domains) else None

    def measure(self, mode):
        samples = []
        totals = defaultdict(float)
        for query, vector, terms in self.corpus.queries:
            start = time.perf_counter_ns()
            if mode.startswith("exhaustive"):
                selected = list(self.postings)
            else:
                graph = self.graph if mode == "gas2_plus_cskg" else None
                selected = route(vector, self.centroids, graph)
            ids = []
            for shard_id in selected:
                ids.extend(self.postings[shard_id])
            ranked = rank_documents(self.corpus, ids, vector, terms, mode != "exhaustive_dense")
            samples.append((time.perf_counter_ns() - start) / 1e6)

            relevant = query.relevant_doc_ids
            totals["recall_at_5"] += metrics.recall_at_k(ranked, relevant, 5)
            totals["recall_at_10"] += metrics.recall_at_k(ranked, relevant, 10)
            totals["mrr"] += metrics.mrr(ranked, relevant)
            totals["ndcg_at_10"] += metrics.ndcg_at_k(ranked, relevant, 10)
            totals["shard_recall"] += bool(set(relevant).intersection(ranked))
            for key, value in metrics.reduction_percentages(self.counts, selected).items():
                totals[key] += value
        result = {key: value / len(samples) for key, value in totals.items()}
        result.update(ari=self.ari, shard_count=len(self.postings), splits_triggered=self.splits)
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


def run_evaluation(embedder="deterministic", dataset=None):
    documents, queries = dataset if dataset is not None else load_builtin_corpus()
    corpus = Corpus(documents, queries, get_encoder(embedder))
    base = Index(corpus, corpus.fingerprints)
    results = {}
    for mode in ("exhaustive_dense", "exhaustive_hybrid", "gas2_centroid_only", "gas2_plus_cskg"):
        results[mode] = base.measure(mode)
    reference = results["gas2_plus_cskg"]
    results["fingerprint_ablation"] = {
        "sf": reference,
        "chunk_mean": Index(corpus, corpus.chunk_means()).measure("gas2_plus_cskg"),
    }
    results["threshold_ablation"] = {"adaptive": reference}
    for threshold in (0.42, 0.60):
        index = Index(corpus, corpus.fingerprints, threshold)
        results["threshold_ablation"][f"fixed_{threshold:.2f}"] = index.measure("gas2_plus_cskg")
    return {
        "embedder": embedder,
        "model": "all-MiniLM-L6-v2" if embedder == "real" else "blake2b-amfs-4-unigram-bigram",
        "dataset_sha256": dataset_digest(documents, queries),
        "documents": len(documents), "queries": len(queries),
        "chunks": len(corpus.chunks), "results": results,
        "lexical": "unique query token coverage (in-memory approximation of ts_rank)",
    }
