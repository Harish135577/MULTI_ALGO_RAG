# multi_algo_rag v1.1.0

A Next.js workspace and FastAPI service for indexing documents, routing queries
across semantic shards and generating answers with citations. PostgreSQL 17
with pgvector stores documents, chunks, embeddings and shard state.

## Quick start

Use Docker Compose v2 from the repository root. For a fresh checkout, copy the
template and set `POSTGRES_PASSWORD` in `.env` to the generated value.

```sh
cp -n .env.example .env
openssl rand -hex 32
```

**macOS on Apple Silicon** — Start Ollama on the host for Metal acceleration.
Compose connects to host Ollama by default.

```sh
ollama pull llama3.1
docker compose up --build
```

**Linux** — Run Ollama in the stack. Pull the model in a second terminal
once the service is running.

```sh
OLLAMA_BASE_URL=http://ollama:11434 docker compose --profile local-llm up --build
```

```sh
docker compose --profile local-llm exec ollama ollama pull llama3.1
```

Open the [workspace](http://localhost:3000/workspace) and check
[API health](http://localhost:8000/api/health). The first embedding request
downloads MiniLM. See [DOCKER.md](DOCKER.md) for existing databases, separate
environment files, NVIDIA support and persistent volumes.

## AMFS and GAS² retrieval

1. **Indexing.** AMFS represents each document with a semantic fingerprint
   `SF(d)`. Each shard maintains the exact resultant (sum of document vectors)
   and normalizes it to obtain its centroid. Welford's online mean and variance
   adapt the assignment threshold as similarity drifts. Low cohesion triggers a
   split check using spherical two-means.
2. **Routing.** GAS² searches up to
   `min(M, max(2, min(8, ceil(log2(max(2, M))) - 1)))` primary shards for
   `M` active shards. This bounds fan-out to O(log M), with six primary shards
   at M = 70. Automatic routing keeps the nearest shard and requires at least
   0.20 cosine similarity for additional shards. One-hop CSKG expansion adds up
   to two neighboring shards to capture cross-shard evidence.
3. **Ranking.** PostgreSQL uses HNSW indexes for cosine search and a GIN index
   for English full-text matching. The lexical branch ranks matches with
   `ts_rank`. Weighted reciprocal rank fusion sums `weight / (60 + rank)`
   across one-based lists, with **1.0 dense** and **0.35 lexical** weights.

## PASE-I live pipeline canvas

The canvas exposes **13 executable algorithms**. Ten require no additional
LLM calls beyond ordinary answer synthesis. Three optional algorithms share
the request's inference budget.

| Stage | No extra LLM calls | Budgeted LLM calls |
| --- | --- | --- |
| Query | — | `hyde`, `multi_query` |
| Routing | `gas2_shard_router`, `metadata_router`, `cskg_expansion` | — |
| Retrieval | `gas2_retrieval`, `dense_vector`, `lexical_fts` | — |
| Reranking | `mmr`, `deduplication` | — |
| Synthesis | `offline_llm_synthesis`, `citation_grounding` | `self_critique` |

PASE-I enforces compatibility bridges between stages, reserves time for
synthesis and checks citations deterministically against retrieved evidence.
Compose defaults to three LLM calls per request and one concurrent Ollama
call per backend process. See [.env.example](.env.example) for time budgets
and concurrency settings.

**Planned** algorithms include `step_back`, `crag`, `self_rag`,
`cohere_rerank` and production SQL `bm25`. The offline evaluator uses
Okapi BM25 (k1 = 1.5, b = 0.75) in place of PostgreSQL lexical scoring.

## Local and BYOK online models

Use native Ollama locally or select an OpenAI-compatible provider in the
workspace — `gemini`, `groq`, `openrouter`, `openai` or `custom`. Online
inference sends the prompt and selected context to the chosen provider.

The workspace keeps request keys in memory and sends them in
`X-LLM-API-Key`. A request key takes precedence over an optional server
default. The provider client validates endpoint addresses to mitigate SSRF
and disables redirects.

## Multi-domain BEIR benchmark

The v1.1.0 run sampled the test splits of `scifact`, `nfcorpus` and `fiqa`
with seed 42 and CPU `all-MiniLM-L6-v2` embeddings. The sample contained
**1,200 documents · 1,917 chunks · 153 queries (24 unanswerable)**.

Dataset SHA-256: `618ac5f8176deb64429fbf110f850ee6c4b94b93b6932a6538a007ddf063b814`

| Configuration | R@10 | MRR | nDCG@10 | Shard recall | Chunks skipped |
| --- | ---: | ---: | ---: | ---: | ---: |
| `exhaustive_dense` | 0.619 | 0.700 | 0.632 | 1.000 | 0.0% |
| `gas2_plus_cskg` | 0.576 | 0.651 | 0.577 | 0.876 | 74.0% |
| `adaptive_cskg_rrf` | 0.567 | 0.656 | 0.567 | 0.876 | 74.0% |
| `gas2_centroid_only` | 0.339 | 0.436 | 0.362 | 0.581 | 91.5% |

**Scaling.** At 1,000 documents and 76 shards, the fixed 33-query cohort
gave `gas2_plus_cskg` 95.0% of exhaustive dense R@10 (0.473 vs 0.498).
It skipped 82.5% of chunks and achieved a 1.6× speedup in mean retrieval
latency. Timing excludes embedding and index construction and varies by run.

**Scope.** These are sampled, augmented multi-domain results. Official BEIR
scores use full collections. The harness adds cross-domain questions and
holds out relevant documents for selected queries. Ranking and shard recall
use answerable queries only. Shard recall measures whether routing retained
at least one relevant document. Cosine-only abstention does not reliably
identify in-domain unanswerable queries. A reranker or LLM verifier would
need separate evaluation.

See the [evaluation guide](backend/eval/README.md#external-beir-comparison)
for the sampling command, scale sweep and report exports.

## Native development

Use Python 3.12, Node.js 22 and a local PostgreSQL 17 database with pgvector
available. Set `DATABASE_URL` in the root `.env` and your shell to the same
database URL. For host Ollama, set `OLLAMA_BASE_URL=http://127.0.0.1:11434`.
Initialize a fresh database once, then start FastAPI from `backend/`.

```sh
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/init_local_db.sql
python3.12 -m venv backend/venv
backend/venv/bin/python -m pip install -r backend/requirements.txt pytest PyYAML httpx2
cd backend
venv/bin/python -m uvicorn main:app --reload
```

Start the frontend in another terminal from the repository root.

```sh
npm ci
npm run dev
```

### Verification

The v1.1.0 backend suite has 225 tests. Run these checks from the repository
root. Next.js generates route types before a clean checkout can pass `tsc`.

```sh
backend/venv/bin/python -m pytest backend/tests/
npx next typegen
npx tsc --noEmit
npm run lint
npm run build
POSTGRES_PASSWORD=ci_placeholder_password docker compose config --quiet
```
