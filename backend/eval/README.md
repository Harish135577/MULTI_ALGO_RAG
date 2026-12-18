# AMFS evaluation

Run from the repository root. The default encoder uses a fixed BLAKE2 key and
NumPy projections of unigrams and bigrams. It exercises the pipeline offline.
Use the locally cached MiniLM encoder for semantic quality measurements.

```sh
backend/venv/bin/python -m backend.eval.run_eval --embedder deterministic
backend/venv/bin/python -m backend.eval.run_eval --embedder real --dataset cases.jsonl --output report.json
```

A mixed JSONL file contains one record per line. Either `id` or `_id` works.
Document order determines ingestion order. The JSON report includes a SHA-256
digest of the normalized records, including their order and relevance judgments.

```jsonl
{"id":"d1","title":"Quorum loss","text":"The leader cannot commit without a majority.","domain":"Distributed Systems"}
{"id":"q1","text":"Can a minority commit?","relevant_doc_ids":["d1"],"primary_domain":"Distributed Systems"}
```

Alternatively, pass a BEIR directory containing `corpus.jsonl`, `queries.jsonl`,
and `qrels/test.tsv`. Positive scores count as binary relevance. Queries without
positive judgments are excluded from that split. ARI is null if any document
lacks a domain. A bridge document has one primary label for ARI.

The built-in cases are authored fixtures, including an interleaved coastal project
designed to exercise splitting. Use held-out external judgments for conclusions
about deployment quality. All variants share chunk embeddings and query vectors.
The exhaustive rows report the reference AMFS partition for comparison and
search every chunk. Both ablations reuse the adaptive fingerprint and CSKG row
as their control. Splits count accepted partitions.

Each document takes its highest chunk score. Ties use document ID. Hybrid scoring
uses 75% cosine and 25% unique query token coverage as a portable lexical proxy.
Shard recall counts queries with at least one relevant document in the search
space before ranking. Reduction percentages average the fraction skipped per query.
Latency includes routing, candidate scoring and ranking, excluding embedding,
index construction and metrics. Timing varies across runs.

## Ranking sweeps and abstention

```sh
backend/venv/bin/python -m backend.eval.run_eval --embedder deterministic \
  --top-k-sweep 3,5,10,20 --output report.json \
  --export-csv results.csv --export-latex results.tex
```

RRF uses the production fusion function with k=60 on dense and positive lexical
matches. Each branch takes up to max(80, largest requested K) chunks. MMR uses
70% relevance relative to the best fused score and subtracts 30% maximum cosine
similarity to already selected documents. The naive and adaptive preset rows
reuse the exhaustive dense and routed CSKG + RRF + MMR measurements respectively.

Every cutoff uses a prefix of the same ranking. Precision divides by K even
when fewer documents are returned. Sweep MRR counts a first hit beyond K as
zero. Summary MRR uses the entire returned ranking.

In mixed JSONL, set `relevant_doc_ids` to an empty list only for known
unanswerable queries. Ranking metrics and shard recall use answerable queries
only. Cost measurements include both groups. The abstention detector flags
an empty ranking or a top result with dense cosine below 0.20. This heuristic
is evaluated separately and does not filter the rankings.
