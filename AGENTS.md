# RTA Agent Instructions (`AGENTS.md`)

Guidance for AI coding agents and contributors working in the **Autonomous Incident & Runbook Triage Agent (RTA)** repository.

## Project Overview

RTA is an SRE operations copilot that ingests production alerts, queries live service/deployment metadata from PostgreSQL (strict read-only SQL), retrieves matching runbook sections via hybrid RAG (`pgvector` HNSW + PostgreSQL `tsvector` FTS fused with Reciprocal Rank Fusion), caches embeddings and normalized triage outputs in Redis, and streams a cited, human-in-the-loop (HITL) remediation plan over SSE to a React/TypeScript operator console.

## Repository Map

- `backend/app/main.py` — FastAPI lifespan (`pgvector` setup, auto-seed, `AsyncPostgresSaver`) and CORS configuration
- `backend/app/config.py` — `pydantic-settings` config (`LLM_MODE=auto|gemini|mock`, Gemini models, Redis/Postgres URLs, LangSmith)
- `backend/app/api/routes.py` — `/health`, `/triage` (SSE), `/triage/{run_id}/decision`, `/api/incidents`, `/api/runbooks`
- `backend/app/agent/`
  - `graph.py` — LangGraph `StateGraph`, Gemini/mock planner, `interrupt()` HITL approval gate
  - `schemas.py` — Strict Pydantic v2 models (`RemediationPlan`, `RemediationStep`, `Citation`, request payloads)
  - `sql_guard.py` — Single-`SELECT` allowlist validator and `READ ONLY` transaction executor
  - `tools.py` — `query_service_state`, `search_runbooks`, `propose_remediation`
- `backend/app/cache/redis_cache.py` — Async Redis cache (`emb:v1:*`, `triage:v1:*`) with timestamp/UUID normalization
- `backend/app/db/` — `pool.py` (psycopg3 async pool + `pgvector`), `schema.sql`, `seed.py` (10 services, 10 deploys, 6 alerts, 18 runbooks / 72 chunks)
- `backend/app/rag/` — `chunker.py`, `embeddings.py` (`gemini-embedding-001` at 768d or deterministic mock), `retriever.py` (Hybrid RRF & `vector_only`)
- `backend/tests/` — Pytest unit & API test suite (`test_sql_guard.py`, `test_rag_and_cache.py`, `test_agent_and_schemas.py`, `test_api.py`)
- `data/runbooks/` — 18 curated SRE Markdown runbooks (`RB-001` through `RB-018`)
- `evals/` — `golden_dataset.json` (20 cases), `evals.py` comparison harness, `results/` (gitignored)
- `frontend/src/` — Vite + React 19 + TypeScript operator console (`App.tsx`, `api/client.ts`, `types/triage.ts`, `components/`)
- `deploy/` — `README_DEPLOY.md` and `deploy_cloudrun.ps1`

## Development Commands

Use the project venv (`.venv/Scripts/python.exe` on Windows, `.venv/bin/python` on POSIX).

```bash
# Start full local stack (PostgreSQL + pgvector, Redis, Backend :8000, Frontend :5173)
docker compose up -d --build

# Backend tests
pytest backend/tests -v

# Lint backend and evals
ruff check backend evals

# Frontend typecheck and production build
npm --prefix frontend run build

# Reseed database & regenerate embeddings (required when switching mock <-> gemini embeddings)
# On Windows host, override RUNBOOKS_DIR if .env uses the Docker path /app/data/runbooks
RUNBOOKS_DIR=./data/runbooks python -m app.db.seed

# Run 20-case evaluation comparison
RUNBOOKS_DIR=./data/runbooks python -m evals.evals --compare
```

## Architecture & Safety Invariants

1. **Read-Only SQL Guard (`backend/app/agent/sql_guard.py`)**:
   - Only single `SELECT` or `WITH ... SELECT` statements are permitted; comments and multi-statement `;` are rejected.
   - Allowed tables are strictly `services`, `deployments`, and `alerts`.
   - `LIMIT` is enforced and capped at `<= 50`. Queries run inside `SET TRANSACTION READ ONLY` with `statement_timeout = '3000ms'`.
2. **Grounded Citations & Schema Resilience (`tools.py`, `graph.py`, `schemas.py`)**:
   - Every citation in `propose_remediation` must match a `chunk_id` or `runbook_id` retrieved during the current run.
   - `RemediationPlan.remediation_steps` enforces `1 <= len <= 6`. `SYSTEM_PROMPT` must stay aligned with `schemas.py`.
   - `tools_node` catches Pydantic `ValidationError` and returns structured JSON errors as a `ToolMessage` so the LLM can self-correct rather than crashing the graph.
3. **Human-in-the-Loop Checkpointing (`graph.py`, `routes.py`)**:
   - Live runs pause at `human_approval_node` via LangGraph `interrupt()` and resume via `Command(resume=...)` backed by `AsyncPostgresSaver`.
4. **Embedding Consistency (`seed.py`, `embeddings.py`)**:
   - Runbook vectors are `768`-dimensional (`runbook_chunks.embedding VECTOR(768)`). Switching between `mock` and `gemini` embeddings requires re-running `app.db.seed` (`force_reseed_runbooks=True`) and flushing Redis `emb:v1:*` / `triage:v1:*` keys.
5. **Windows Async Event Loop**:
   - `psycopg3` async requires `asyncio.SelectorEventLoop` on Windows (`loop_factory=asyncio.SelectorEventLoop` in CLI scripts like `seed.py` and `evals.py`).
6. **Secrets & Environment**:
   - Never create, commit, or log real API keys or `.env` files. Keep `.env.example` updated when adding config variables.

## Current Known Caveats

- **Hybrid RRF Top-1 tie-break (`backend/app/rag/retriever.py`)**: With live `gemini-embedding-001` embeddings, Hybrid RRF keeps `100%` Recall@5, but the flat `+0.004` `Remediation` section boost causes Top-1 flips on `CASE-09` and `CASE-14` (`90%` Top-1 vs. `100%` vector-only).
- **Gemini Free Tier quota**: Both `gemini-helium` and `gemini-4-hydrogen` enforce a 20 requests/day (`RPD`) limit on Free Tier; full 20-case live LLM benchmarks require a Paid Tier `GEMINI_API_KEY`.
- **Lint baseline**: Existing `ruff` warnings exist in `backend/app/agent/tools.py` (`BLE001`), `backend/app/api/routes.py` (`BLE001`), `backend/app/db/seed.py` (`SIM117`), and `evals/evals.py` (`BLE001`).

## Gemini API Guidelines

- Before writing Gemini API code, check the `geminiDocs` MCP server (`gemini_search_docs` / `gemini_get_doc`).
- For direct documentation lookups, use https://aistudio.google.com/llms.txt as a documentation reference index, or append `.md` to any doc page URL (for example, https://aistudio.google.com/docs/models.md).
- Always use the current Google GenAI SDK (`google-genai` for Python, `@google/genai` for TypeScript/JavaScript). Never use legacy SDKs (`google-generativeai` or `@google/generative-ai`).
- Use the Interactions API (`client.interactions.create`) for new applications unless a specific feature requires `generateContent`.
- Use current recommended models (https://aistudio.google.com/docs/models.md) and avoid deprecated models.
