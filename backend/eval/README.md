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
and `qrels/test.tsv` (falling back to `qrels/dev.tsv`). Positive scores count as binary relevance. Queries without
positive judgments are excluded from that split. ARI is null if any document
lacks a domain. A bridge document has one primary label for ARI.

The built-in cases are authored fixtures, including an interleaved coastal project
designed to exercise splitting. Use held-out external judgments for conclusions
about deployment quality. All variants share chunk embeddings and query vectors.
The exhaustive rows report the reference AMFS partition for comparison and
search every chunk. Both ablations reuse the adaptive fingerprint and CSKG row
as their control. Splits count accepted partitions.

Each document takes its highest chunk score. Ties use document ID. Hybrid scoring
uses 75% cosine and 25% in-memory Okapi BM25 (k1=1.5, b=0.75). For each
distinct query term, IDF is `ln(1 + (N - df + 0.5) / (df + 0.5))`. N, term
document frequencies and average length use all indexed chunks at each scale.
Hybrid scoring divides BM25 by the highest candidate BM25 score for that query,
with all zeros for no matches. Production lexical ranking uses PostgreSQL
`ts_rank`, so lexical rankings can differ.

For M active shards, the automatic primary limit is zero for M <= 0 and
`min(M, max(2, min(8, ceil(log2(max(2, M))) - 1)))` otherwise. This O(log M)
fan-out allows six primary shards at M=70. Automatic routing keeps the nearest
shard and requires cosine similarity rounded to four decimals of at least 0.20
for additional shards. An explicit routing `top_k` takes that many nearest
available shards. Retrieval result limits are independent. CSKG adds at most
two distinct one-hop neighbors across all primary shards.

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

RRF uses the production fusion function with k=60, dense weight 1.0 and
lexical weight 0.35. It sums `weight / (60 + rank)` using one-based dense
ranks and raw positive BM25 ranks. Each branch takes up to max(80, largest
requested K) chunks. MMR uses 70% relevance relative to the best fused score and subtracts 30% maximum cosine
similarity to already selected documents. The naive preset reuses exhaustive dense.
The Adaptive preset (`adaptive_cskg_rrf`) applies production text deduplication
after CSKG + RRF and before document collapse. The separate
`gas2_cskg_rrf_mmr` row measures the MMR ablation. For compatibility, JSON
from older CLI invocations retains the Eval-2 `adaptive_cskg_rrf_mmr` alias.
Use `--export-md`, `--beir-dir` or either new sweep to include the current
Adaptive row in JSON. All human-readable tables use the current preset.

Every cutoff uses a prefix of the same ranking. Precision divides by K even
when fewer documents are returned. Sweep MRR counts a first hit beyond K as
zero. Summary MRR uses the entire returned ranking.

In mixed JSONL, set `relevant_doc_ids` to an empty list only for known
unanswerable queries. Ranking metrics and shard recall use answerable queries
only. Cost measurements include both groups. The abstention detector flags
an empty ranking or a top result with dense cosine below 0.20. This heuristic
is evaluated separately and does not filter the rankings.

## External BEIR comparison

Run this optional command once to cache [BEIR releases](https://github.com/beir-cellar/beir)
under `backend/eval/.cache/beir/`. Only the fetch command downloads archives.

```sh
backend/venv/bin/python -m backend.eval.fetch_beir scifact nfcorpus fiqa
```

Generate all four reports from the same run with a locally cached CPU
`all-MiniLM-L6-v2` model. Paths are relative to the repository root.

```sh
backend/venv/bin/python -m backend.eval.run_eval --embedder real --beir-dir backend/eval/.cache/beir/scifact --beir-dir backend/eval/.cache/beir/nfcorpus --beir-dir backend/eval/.cache/beir/fiqa --max-docs-per-domain 400 --max-queries-per-domain 50 --seed 42 --abstention-sweep --scale-sweep 100,250,500,1000 --top-k-sweep 3,5,10,20 --output paper.json --export-md paper.md --export-csv paper.csv --export-latex paper.tex
```

One `--beir-dir` samples a single collection. Repeat for two to four distinct
directory names. Defaults are 300 documents and 50 queries per collection.
Use `--dataset PATH` for an uncapped single directory or mixed JSONL.
Positive judgments are kept together. A query that would exceed the document
cap is skipped. Remaining slots are filled by seeded reservoir sampling.
The directory name provides the domain label for ARI, which is informative
only across domains.

Mixed runs namespace IDs and add one synthetic two-part question per domain
pair using the union of both gold sets. Within each domain the sampler
reserves an answerable query and targets `--unanswerable-ratio 0.15` of
the query limit for holdouts (zero disables them). All known positive documents
for held-out questions are excluded, including from distractors. Overlapping
judgments and small samples can change the realized ratio. Empty gold sets
mean unanswerable within the available judgments. Other texts may still
contain answers. Report these as sampled, augmented experiments separately
from official full-collection BEIR results.

## Reading the tables

- `--abstention-sweep` reuses top-ranked chunk cosines from each primary
  method at 0.15 through 0.50 in steps of 0.05. A score strictly below the
  threshold predicts unanswerability. FPR divides false abstentions by
  answerable queries. Undefined metrics appear as N/A, JSON null or empty
  CSV fields. No threshold is selected. Choose one on independent development
  judgments before inspecting test results.
- `--scale-sweep` uses nested document samples and a fixed query cohort whose
  complete gold sets fit the smallest point. It sorts sizes, caps them at
  the available corpus and merges duplicates. Build time measures one shared
  in-memory AMFS index per size, including partitioning, graph construction
  and postings, with embeddings reused. Mean and P95 are per-query retrieval
  times in milliseconds. Recall@10 uses the same answerable cohort throughout.
- CSV distinguishes comparison, abstention and scale rows in the `table`
  column. Markdown and LaTeX round to three decimals. Use JSON or CSV for
  full precision and the dataset digest for reproducibility.
