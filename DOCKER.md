# Docker quick start

Use Docker Compose v2 or newer from the repository root. Both images use the root build context. The first build downloads npm and Python dependencies, CPU PyTorch wheels and Google Fonts. The first embedding request downloads MiniLM into the persistent `hf_cache` volume.

## Configure once

For a fresh checkout, run the following commands. If you already have a native `.env`, use `cp .env.example .env.docker` instead of the first command. In each Compose shell set `export COMPOSE_ENV_FILES=.env.docker` to keep native settings separate.

```sh
cp -n .env.example .env
openssl rand -hex 32
```

Set `POSTGRES_PASSWORD` to the generated value in the Compose env file. Use URL-safe characters for the password, user and database name. Keep the same credentials when reusing an existing volume. The template lists all optional server keys, scraper and inference settings. Prefer the workspace's in-memory keys on shared machines.

## macOS with Apple Silicon

Start Ollama on the Mac for Metal acceleration. If Docker Desktop cannot reach Ollama, check that the host listener accepts connections from Docker Desktop and restrict access with your firewall.

```sh
ollama pull llama3.1
docker compose up --build
```

Open [the workspace](http://localhost:3000/workspace) using `localhost` to match FastAPI CORS. Check [API health](http://localhost:8000/api/health). The backend defaults to `http://host.docker.internal:11434`. Online providers also work without Ollama.

## Linux or all-in-one

For NVIDIA acceleration, install the NVIDIA Container Toolkit on the host and uncomment the GPU reservation under `ollama` in Compose. Otherwise the service uses CPU inference.

```sh
OLLAMA_BASE_URL=http://ollama:11434 docker compose --profile local-llm up --build
```

In another terminal, run `docker compose --profile local-llm exec ollama ollama pull llama3.1`. The profile shares the backend network namespace. Compose maps the exact service URL above to loopback for the existing URL validator. No Ollama or PostgreSQL port is published. Models persist in `ollama_data`.

## Configuration

- Compose constructs `DATABASE_URL` from `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` using `postgres:5432`. The native `DATABASE_URL` remains independent.
- `NEXT_PUBLIC_API_URL` is the browser-facing HTTP(S) address. Compose supplies it at build and startup. Recreate the frontend after changing it. The Docker runner inserts the startup value into the prerendered HTML. `NEXT_STANDALONE=1` is internal to the image build. Native development retains `NEXT_PUBLIC_API_BASE` and its existing fallback.
- `USE_PASE_ORCHESTRATOR` defaults to true in Compose. `OLLAMA_MAX_CONCURRENCY` limits native inference per process. `LLM_MAX_CALLS` and each mode's budget and reserve in seconds control optional inference. See `.env.example` for defaults.
- The optional scraper is external. Set `SCRAPER_API_URL` if it is not on the host at port 8001. Keep provider credentials out of public variables and image build arguments.

## Existing PostgreSQL volume

The initialization script runs only on an empty data directory. Back up the existing database, stop writes and apply both migrations in order. Use a volume compatible with PostgreSQL 17. Restore a logical dump into a new cluster for a major-version change.

```sh
set -e
umask 077
docker compose up -d --wait postgres
docker compose stop frontend backend
docker compose exec -T postgres sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "rag-$(date +%Y%m%d-%H%M%S).dump"
for file in backend/migrations/001_amfs_schema_unification.sql backend/migrations/002_amfs_hnsw_indexes.sql; do
  docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$file"
done
```

Review warnings about legacy rows before restarting with the same mode command. `docker compose --profile local-llm down` keeps volumes. Adding `-v` deletes the database, embedding cache and containerized models.
