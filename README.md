# Autonomous Incident & Runbook Triage Agent (RTA)

An FDE-style SRE operations copilot that ingests raw production alerts (e.g., high database CPU, HTTP 502 spikes, JWKS auth failures, Redis evictions), queries live service and deployment metadata from PostgreSQL, retrieves matching remediation procedures via hybrid RAG (`pgvector` + PostgreSQL Full-Text Search), caches embeddings and normalized triage outputs in Redis, and streams a cited, human-in-the-loop (HITL) remediation plan over Server-Sent Events (SSE) to a TypeScript React operator console.

---

## Architecture

```mermaid
flowchart LR
    UI["Vite + React + TypeScript Console\n(Nginx :5173 / Vercel)"] -- "POST /triage (SSE)\nPOST /triage/{run_id}/decision" --> API["FastAPI Async API\n(Docker / Cloud Run :8000)"]
    API --> LG["LangGraph HITL Agent\n(Gemini Helium or Mock Fallback)"]
    LG -- "1. query_service_state\n(Read-Only SQL)" --> PG[("PostgreSQL 16 + pgvector\nservices, deployments, alerts,\ntriage_runs, runbook_chunks")]
    LG -- "2. search_runbooks\n(Hybrid Vector + FTS RRF)" --> PG
    LG -- "3. propose_remediation\n+ interrupt()" --> API
    API <--> RD[("Redis 7 / Upstash\nEmbedding & Normalized Response Cache")]
    LG -. "Traces, Latency, Cost" .-> LS["LangSmith Observability"]
```

### How a Triage Run Works
1. **Alert Ingestion & Normalization (`POST /triage`)**: The operator submits a raw alert payload (and optional `service_hint`). A `triage_runs` record is created in PostgreSQL, and Redis is checked for a normalized match (`triage:v1:<sha256>`), stripping volatile ISO timestamps and UUIDs so repeated alerts hit cache cleanly.
2. **Service Metadata Correlation (`query_service_state`)**: On a cache miss, the LangGraph agent executes a validated read-only `SELECT` query against `services`, `deployments`, and `alerts` inside a `READ ONLY` PostgreSQL transaction (`3000ms` `statement_timeout`, `LIMIT <= 50`).
3. **Hybrid Runbook Retrieval (`search_runbooks`)**: Queries `runbook_chunks` using both `pgvector` HNSW cosine similarity (`768`-dimensional embeddings, cached in Redis under `emb:v1:*`) and PostgreSQL `ts_rank_cd` full-text search, fused via **Reciprocal Rank Fusion (RRF)** with `service_tags` and remediation-section boosts.
4. **Grounded Remediation & HITL Gate (`propose_remediation` + `interrupt()`)**: Validates the output against the strict Pydantic `RemediationPlan` schema, verifies every citation references a `chunk_id` or `runbook_id` returned during the run, streams the plan to the UI, and pauses execution at a PostgreSQL-persisted LangGraph `interrupt()`.
5. **Operator Decision (`POST /triage/{run_id}/decision`)**: An operator inspects cited runbook sections in the UI drawer and submits **Approve** or **Reject** with audit notes, resuming the LangGraph checkpoint and finalizing `triage_runs`.

---

## Tech Stack

| Layer | Technology |
|---|---|
| **Agent & Orchestration** | LangGraph (`StateGraph`, `interrupt()`, `AsyncPostgresSaver`), LangChain Core |
| **LLM & Embeddings** | Google Gemini (`gemini-helium` + `gemini-embedding-001` at `768d`) with deterministic offline `mock` fallback (`LLM_MODE=auto\|gemini\|mock`) |
| **Database & Vector Search** | PostgreSQL 16 + `pgvector` (`HNSW` cosine index + `GIN` `tsvector` full-text index), `psycopg3` + `psycopg_pool` |
| **Caching** | Redis 7 (`redis.asyncio`, Upstash `rediss://` compatible) |
| **Backend API** | FastAPI, Uvicorn, `sse-starlette`, Pydantic v2 / `pydantic-settings` |
| **Frontend UI** | Vite, React 19, TypeScript, `lucide-react`, native `ReadableStream` SSE client |
| **Observability & Evals** | LangSmith (`LANGCHAIN_TRACING_V2`), 20-case `evals/golden_dataset.json` + `evals/evals.py` |
| **Packaging & Infra** | Docker & Docker Compose, Nginx, GCP Cloud Run script, Vercel SPA config |

---

## Repository Structure

```text
RTA/
├── backend/
│   ├── Dockerfile                    # Multi-stage/uv Python 3.13 container for Cloud Run & Compose
│   ├── app/
│   │   ├── main.py                   # FastAPI lifespan (pgvector init, auto-seed, AsyncPostgresSaver)
│   │   ├── config.py                 # pydantic-settings configuration & LangSmith env setup
│   │   ├── api/routes.py             # /health, /triage (SSE), /triage/{run_id}/decision, /api/*
│   │   ├── agent/
│   │   │   ├── graph.py              # LangGraph StateGraph, Gemini/mock planner, HITL interrupt()
│   │   │   ├── schemas.py            # RemediationPlan, RemediationStep, Citation, request models
│   │   │   ├── sql_guard.py          # Allowlist + single-SELECT validator & READ ONLY executor
│   │   │   └── tools.py              # query_service_state, search_runbooks, propose_remediation
│   │   ├── cache/redis_cache.py      # Async Redis cache + alert normalization (UUID/timestamp strip)
│   │   ├── db/
│   │   │   ├── pool.py               # AsyncConnectionPool with pgvector type registration
│   │   │   ├── schema.sql            # Relational + pgvector + FTS schema & indexes
│   │   │   └── seed.py               # Idempotent seeder (10 services, 10 deploys, 6 alerts, 18 runbooks)
│   │   └── rag/
│   │       ├── chunker.py            # Frontmatter + section-level Markdown runbook parser
│   │       ├── embeddings.py         # Gemini embeddings + deterministic 768d mock embedder
│   │       └── retriever.py          # Hybrid RRF (pgvector + FTS) and vector_only modes
│   └── tests/                        # Unit & API tests (SQL guard, RAG/cache, LangGraph HITL, SSE)
├── data/runbooks/                    # 18 SRE runbooks (RB-001 through RB-018)
├── evals/
│   ├── golden_dataset.json           # 20 curated production alert test cases
│   ├── evals.py                      # Before vs. After (cold & warm cache) evaluation harness
│   └── results/                      # Saved JSON benchmark reports (latest_eval.json)
├── frontend/
│   ├── Dockerfile                    # Node 22 build -> Nginx 1.27 static SPA
│   ├── vercel.json                   # Vercel SPA rewrite rules
│   └── src/
│       ├── App.tsx                   # Operator console layout, SSE stream handler, history sidebar
│       ├── api/client.ts             # Streaming POST SSE parser & REST helpers
│       ├── types/triage.ts           # Strict TypeScript interfaces for SSE & remediation plans
│       └── components/               # AlertComposer, LiveStreamTimeline, RemediationCard, RunbookDrawer
├── deploy/
│   ├── README_DEPLOY.md              # Step-by-step Neon/Supabase, Upstash, Cloud Run & Vercel guide
│   └── deploy_cloudrun.ps1           # Cloud Build + gcloud run deploy script
├── docker-compose.yml                # pgvector/pgvector:pg16, redis:7-alpine, backend, frontend
├── pyproject.toml                    # Dependencies, setuptools package discovery, pytest & ruff config
└── .env.example                      # Environment variable template
```

---

## Quick Start (Docker Compose)

1. **Create your `.env` file** (optional if running in offline `mock` mode):
   ```bash
   cp .env.example .env
   ```
   - Leave `GEMINI_API_KEY` empty to run in deterministic `mock` mode (all SQL queries, hybrid pgvector+FTS RAG, Redis caching, SSE streaming, and LangGraph HITL checkpoints still run against real PostgreSQL and Redis).
   - Set `GEMINI_API_KEY` (and optionally `LANGSMITH_API_KEY` + `LANGCHAIN_TRACING_V2=true`) to use live `gemini-helium` + `gemini-embedding-001` with LangSmith tracing.

2. **Start the full stack**:
   ```bash
   docker compose up -d --build
   ```

3. **Open the services**:
   - **Operator Console UI**: `http://localhost:5173`
   - **FastAPI Swagger Docs**: `http://localhost:8000/docs`
   - **Health Endpoint**: `http://localhost:8000/health`

On startup, the backend automatically initializes `pgvector`, creates the schema, seeds the relational tables (`10` services, `10` deployments, `6` alerts), and embeds all `18` runbooks (`72` chunks) into `runbook_chunks`.

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | `postgresql://rta:rta_password@localhost:5432/rta` | PostgreSQL connection string (`pgvector` required) |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis URL (`rediss://` supported for Upstash) |
| `LLM_MODE` | `auto` | `auto` (Gemini when key is set, else `mock`), `gemini`, or `mock` |
| `GEMINI_API_KEY` | `""` | Google Gemini API key |
| `GEMINI_MODEL` | `gemini-helium` | Chat model used by LangGraph agent |
| `GEMINI_EMBEDDING_MODEL` | `gemini-embedding-001` | Embedding model (`output_dimensionality=768`) |
| `EMBEDDING_DIM` | `768` | Vector dimension matching `runbook_chunks.embedding` |
| `LANGCHAIN_TRACING_V2` | `false` | Set `true` (or provide `LANGSMITH_API_KEY`) to log traces |
| `LANGSMITH_API_KEY` | `""` | LangSmith API key (also checks `LANGCHAIN_API_KEY`) |
| `LANGCHAIN_PROJECT` | `rta-triage-copilot` | LangSmith project name |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed frontend origins |
| `AUTO_SEED_ON_STARTUP` | `true` | Automatically apply schema and seed runbooks on boot |
| `VITE_API_BASE_URL` | `http://localhost:8000` | Backend API base URL baked into frontend build |

> **Note when switching between `mock` and `gemini` embeddings:** If the database was seeded in `mock` mode and you later configure `GEMINI_API_KEY`, re-run `python -m app.db.seed` so stored `runbook_chunks.embedding` vectors are regenerated with `gemini-embedding-001`.

---

## API Reference

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Checks PostgreSQL, `pgvector` extension, Redis `PING`, chunk count, and active `llm_mode` |
| `POST` | `/triage` (alias `/api/triage`) | Accepts `{ alert_text, service_hint?, bypass_cache? }` and streams SSE events |
| `POST` | `/triage/{run_id}/decision` (alias `/api/triage/{run_id}/decision`) | Accepts `{ decision: "approved" \| "rejected", operator_notes? }`, resumes LangGraph `interrupt()`, and updates `triage_runs` |
| `GET` | `/api/incidents` | Lists seeded firing `alerts` and recent `triage_runs` audit history |
| `GET` | `/api/incidents/{run_id}` | Fetches full details for a single `triage_runs` record |
| `GET` | `/api/runbooks` | Lists metadata for all loaded SRE runbooks |
| `GET` | `/api/runbooks/{runbook_id}` | Returns full Markdown and chunked sections for the UI citation drawer |

### SSE Event Sequence (`POST /triage`)
`status` → `cache` → `tool_start` / `tool_result` (for `query_service_state`, `search_runbooks`, `propose_remediation`) → `proposal` → `approval_required` → `done` (or `error`).

---

## Seeded Runbook Corpus (`data/runbooks/`)

The repository ships with **18 curated SRE runbooks** (`72` section chunks):

- `RB-001` PostgreSQL High CPU & Runaway Queries
- `RB-002` PgBouncer & Database Connection Pool Exhaustion
- `RB-003` API Gateway Upstream 502 Bad Gateway Spike
- `RB-004` Auth Service 401/403 & JWKS JWT Verification Failure
- `RB-005` Redis Evictions & Cache Stampede Mitigation
- `RB-006` Kubernetes Container OOMKilled (Exit Code 137)
- `RB-007` Kafka Consumer Group Lag & Partition Rebalance Storm
- `RB-008` Ingress TLS Certificate Expiration & Handshake Failure
- `RB-009` CoreDNS Lookup Timeouts & Egress Resolution Latency
- `RB-010` Primary DB Disk Pressure & Uncheckpointed WAL Bloat
- `RB-011` Edge Rate Limiter False-Positive 429 Surge
- `RB-012` PostgreSQL Read Replica Replication Lag
- `RB-013` Kubernetes CrashLoopBackOff After Release or Config Change
- `RB-014` Downstream Timeout & Circuit Breaker Open
- `RB-015` PostgreSQL Row Lock Contention & Migration Deadlocks
- `RB-016` Outbound Webhook Worker Queue Saturation
- `RB-017` CDN Origin 504 Gateway Timeout
- `RB-018` Database Credential Rotation Auth Mismatch

---

## Local Development, Tests & Evaluation

### 1. Python Environment & Unit/API Tests
```bash
uv pip install --python .venv/Scripts/python.exe -e ".[dev]"   # Windows
# or: uv sync --extra dev

pytest backend/tests -v
```
Tests cover:
- Read-only SQL validation (`test_sql_guard.py`: blocks `DROP`, `DELETE`, `INSERT`, `UPDATE`, multi-statement `;`, comments, and non-allowlisted tables; caps `LIMIT <= 50`).
- Runbook chunking, deterministic vector normalization, and volatile timestamp/UUID cache normalization (`test_rag_and_cache.py`).
- Grounded citation enforcement and LangGraph `interrupt()` + `Command(resume=...)` HITL lifecycle (`test_agent_and_schemas.py`).
- FastAPI `/health`, SSE stream lifecycle, and `/triage/{run_id}/decision` (`test_api.py`).

### 2. Frontend Typecheck & Build
```bash
cd frontend
npm install
npm run build   # runs tsc -b && vite build
```

### 3. 20-Case Evaluation Benchmark (`evals.py`)
With Docker PostgreSQL (`pgvector`) and Redis running:
```bash
python -m evals.evals --compare
```
> **Note on running outside Docker:** If `.env` sets `RUNBOOKS_DIR=/app/data/runbooks` (the container path), override `RUNBOOKS_DIR` to the local `./data/runbooks` path when running `app.db.seed` or `evals.evals` directly on the host.

Compares **Before** (vector-only `top_k=2`, no cache) vs. **After** (hybrid `pgvector` + FTS RRF `top_k=5`, cold & warm Redis cache) across all 20 incidents in [golden_dataset.json](evals/golden_dataset.json) and writes results to `evals/results/latest_eval.json`.

#### A. Live Gemini Retrieval Benchmark (`gemini-embedding-001`, 768d, 20/20 cases)
Measured after reseeding all 18 runbooks (`72` chunks) into PostgreSQL with live `gemini-embedding-001` embeddings:

| Retrieval Suite | Recall@K | Top-1 Accuracy | Embedding Cache Hit | P50 Latency | P95 Latency |
|---|---:|---:|---:|---:|---:|
| Vector-Only `top_k=2` (No Cache) | 100.0% | 100.0% | 0.0% | 515.05 ms | 1317.93 ms |
| Hybrid RRF `top_k=5` (Cold Cache) | 100.0% | 90.0% | 0.0% | 606.40 ms | 895.79 ms |
| Hybrid RRF `top_k=5` (Warm Redis Embedding Cache) | 100.0% | 90.0% | 100.0% | **50.07 ms** | **72.49 ms** |

- Redis embedding caching cuts retrieval **P50 latency by 12.1×** (`606.40 ms` → `50.07 ms`) and **P95 by 12.4×** (`895.79 ms` → `72.49 ms`).
- Hybrid RRF maintained **100.0% Recall@5**; the two Top-1 flips (`CASE-09`, `CASE-14`) occurred because the flat `+0.004` `Remediation` section boost in [retriever.py](backend/app/rag/retriever.py) let a weaker runbook's `#2` remediation chunk edge out a higher-scoring runbook's `#0` chunk.

#### B. Live Gemini LLM Observations (Free Tier Quota-Limited Sample)
A full 20-case `Before` + `After` agent comparison requires `40` multi-turn runs (`~120–200` LLM calls). On the Google AI Studio **Free Tier**, both `gemini-helium` and `gemini-4-hydrogen` enforce a **20 requests/day (`RPD`)** cap per model (`429 RESOURCE_EXHAUSTED`), so a full 20-case live LLM run requires a **Paid Tier** API key.

Measured single-turn latency probes (no tool loop):

| Model / Config | Latency | Reasoning Tokens |
|---|---:|---:|
| `gemini-helium` (default thinking) | 7.13 s | 61 |
| `gemini-helium` (`thinking_level="low"`) | 6.11 s | 11 |
| `gemini-helium` (`thinking_level="minimal"`) | 40.60 s | 11 |
| `gemini-4-hydrogen` (default thinking) | 2.56 s | 19 |
| `gemini-3.5-flash` (default thinking) | 11.35 s | 100 |

Measured end-to-end multi-turn agent triage runs (`query_service_state` → `search_runbooks` → `propose_remediation`, with `gemini-embedding-001`):

| Model & Suite | Sample | Tool-Call Accuracy | Retrieval Recall | Citation Faithfulness | Latency |
|---|---|---:|---:|---:|---|
| `gemini-4-hydrogen` (`Hybrid RRF top_k=5`, traced probe) | `CASE-01` (1/1) | 100.0% | 100.0% | 100.0% | 26.46 s (4 turns) |
| `gemini-4-hydrogen` (`Vector-Only top_k=2`, No Cache) | `CASE-01`–`CASE-03` (3/3 before RPD cap) | 100.0% | 100.0% | 100.0% | 91.3 s / 92.1 s / 155.3 s |

> In `evals.py`, `CASE-01`–`CASE-03` reflect Free Tier RPM backoff retries in addition to multi-turn reasoning time. Re-run `python -m evals.evals --compare` with a Paid Tier `GEMINI_API_KEY` to populate a complete 20/20 live LLM report in `evals/results/latest_eval.json`.

#### C. Deterministic Offline Pipeline Benchmark (`mock` LLM mode, 20/20 cases)
Full 20-case baseline saved in `evals/results/latest_eval.json`:

| Suite | Tool-Call Accuracy | Retrieval Recall | Citation Faithfulness | Cache Hit Rate | P50 Latency | P95 Latency |
|---|---:|---:|---:|---:|---:|---:|
| Before (Vector-Only `top_k=2`, No Cache) | 100.0% | 100.0% | 100.0% | 0.0% | 161.19 ms | 190.44 ms |
| After (Hybrid RRF `top_k=5`, Cold Cache) | 100.0% | 100.0% | 100.0% | 0.0% | 164.37 ms | 208.63 ms |
| After (Hybrid RRF `top_k=5`, Warm Redis Cache) | 100.0% | 100.0% | 100.0% | 100.0% | **1.05 ms** | **1.43 ms** |

---

## Cloud Deployment

Production deployment templates and instructions for **Neon / Supabase** (`pgvector`), **Upstash Redis**, **GCP Cloud Run**, and **Vercel** are documented in [deploy/README_DEPLOY.md](deploy/README_DEPLOY.md) and [deploy/deploy_cloudrun.ps1](deploy/deploy_cloudrun.ps1).
