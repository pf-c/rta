# RTA Future Scope & Roadmap

Planned improvements and follow-up work for the **Autonomous Incident & Runbook Triage Agent (RTA)**, grounded in current codebase behavior and benchmark findings.

## 1. Retrieval Quality & Ranking Fixes (Near Term)
- **Fix Hybrid RRF Top-1 flips (`CASE-09`, `CASE-14`)**: Replace the flat `+0.004` `Remediation` section boost in `backend/app/rag/retriever.py` with a tie-breaker or multiplicative boost (or runbook-level score aggregation before selecting the best remediation chunk) to restore `100%` Top-1 accuracy alongside `100%` Recall@5.
- **Tighten FTS query construction**: Replace broad OR-joined `to_tsquery` over noisy alert terms with stopword filtering / weighted `ts_rank` so unrelated tokens (e.g., generic timeout/worker terms) do not inflate false-positive lexical matches.
- **Embedding-mode drift detection**: Store the active embedding model name and dimension alongside `runbook_chunks` (or a metadata table) so startup logs warn—or auto-reseed—when switching between `mock` and `gemini` embeddings.
- **Optional reranker stage**: Benchmark adding a lightweight cross-encoder or Gemini calibrated relevance reranking step when the runbook corpus grows beyond ~100 documents.

## 2. Evaluation & Benchmarking
- **Full 20/20 live Gemini benchmark**: Run `python -m evals.evals --compare` on a Paid Tier `GEMINI_API_KEY` (avoiding the Free Tier 20 RPD cap) to populate a complete live LLM report in `evals/results/latest_eval.json`.
- **Track cost, tokens, and turns per run**: Capture `input_tokens`, `output_tokens`, `reasoning_tokens`, `cache_read` tokens, and LangGraph iteration counts in both `triage_runs` and `evals/evals.py`.
- **Expand golden dataset**: Add cases beyond the current 20 happy-path alerts—including ambiguous/multi-cause incidents, noisy stack traces, missing-service alerts, prompt-injection attempts in alert payloads, and out-of-corpus incidents where the agent should abstain or escalate.
- **Quality rubric & CI gate**: Add automated step-safety and command-validity grading (e.g., dry-run / LLM-as-a-judge rubric) and run the deterministic `mock` benchmark plus `pytest` / `ruff` / `tsc` checks in CI on every PR.

## 3. Agent & Model Reliability
- **Reduce redundant tool calls & latency**: Tune `SYSTEM_PROMPT` and expose configurable `thinking_level` (`low` / `medium` / `high`) to reduce duplicate `query_service_state` and `search_runbooks` calls observed during live Gemini runs.
- **Rate-limit fallback & resilience**: Add graceful retry/fallback handling for `429 RESOURCE_EXHAUSTED` errors (e.g., bounded exponential backoff and optional fallback model or degraded read-only retrieval mode).
- **Regression tests for schema self-correction**: Add unit tests verifying that `tools_node` returns a `ToolMessage` on Pydantic `ValidationError` and that the agent recovers on the next iteration.
- **Code hygiene**: Clear the remaining `ruff` warnings (`BLE001` in `tools.py`, `routes.py`, `evals.py`, and `SIM117` in `seed.py`).
- **Gemini API modernization**: Evaluate adopting the official `google-genai` SDK Interactions API (`client.interactions.create`), evaluating current recommended models (`gemini-4-hydrogen`, `gemini-4-neon`), and benchmarking `gemini-embedding-2` against `gemini-embedding-001`.

## 4. Production SRE Integrations
- **Live alert ingestion**: Add authenticated webhook receivers for PagerDuty, Alertmanager, Opsgenie, and Datadog with deduplication and alert grouping.
- **Read-only telemetry connectors**: Extend the toolset beyond static PostgreSQL metadata with sandboxed, read-only connectors for Prometheus/PromQL, Loki/logs, Kubernetes events, and recent GitHub commits/PRs.
- **Action execution & approvals**: Integrate Slack/Teams interactive approval buttons tied to the existing LangGraph `interrupt()` checkpoint, followed by opt-in, allowlisted runbook execution (e.g., dry-run first, explicit blast-radius limits).
- **Runbook sync pipeline**: Automatically ingest, diff, and re-embed runbooks from Git repositories via CI/webhook instead of manual reseeding.

## 5. Security, Compliance & Multi-Tenancy
- **Authentication & RBAC**: Add SSO/OIDC operator authentication, role-based approval permissions (e.g., only on-call SREs can approve `risk_level: high` steps), and tenant scoping on `triage_runs` and `runbook_chunks`.
- **PII & secret redaction**: Scrub tokens, API keys, emails, and customer identifiers from raw alert payloads before sending them to external LLMs, Redis cache, or LangSmith traces.
- **Immutable audit trail**: Export approval/rejection decisions, SQL queries executed, and operator notes to append-only audit storage.

## 6. Operator Console (Frontend) & Observability
- **Triage analytics dashboard**: Surface cache hit rate, P50/P95 latency, token cost, and approval/rejection rates directly in the React console.
- **Operator feedback loop**: Add thumbs-up/down and corrected-runbook tagging on remediation cards to feed real incidents back into `evals/golden_dataset.json`.
- **UX polish**: Add search/filter for incident history, SSE reconnection/replay on dropped connections, copy-command buttons with risk badges, and keyboard shortcuts for triage review.
- **Unified observability**: Emit OpenTelemetry traces/metrics (Prometheus endpoint for API latency, Redis hit ratio, tool error counts, and LLM 429 rate) alongside LangSmith.
