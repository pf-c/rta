from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Literal

# Allow running from repo root without manually setting PYTHONPATH
ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agent.graph import build_triage_graph, run_triage_until_interrupt
from app.agent.tools import RunToolContext
from app.cache.redis_cache import RedisCache
from app.config import Settings, get_settings
from app.db.pool import create_db_pool, ensure_pgvector_extension
from app.db.seed import ensure_schema_and_seed
from app.rag.embeddings import EmbeddingService
from app.rag.retriever import HybridRunbookRetriever
from langgraph.checkpoint.memory import MemorySaver

GOLDEN_PATH = Path(__file__).with_name("golden_dataset.json")
RESULTS_DIR = Path(__file__).with_name("results")


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


def _check_citation_faithfulness(
    plan: dict[str, Any] | None,
    ctx: RunToolContext,
    expected_runbooks: list[str],
) -> tuple[bool, bool]:
    """Return (citation_grounded, expected_runbook_hit)."""
    if not plan or not plan.get("citations"):
        return False, False
    citations = plan["citations"]
    grounded = all(
        (c.get("chunk_id") in ctx.retrieved_chunks)
        or any(ch.runbook_id == c.get("runbook_id") for ch in ctx.retrieved_chunks.values())
        for c in citations
    )
    cited_rbs = {c.get("runbook_id") for c in citations}
    rb_hit = any(rb in cited_rbs for rb in expected_runbooks)
    return grounded, rb_hit


async def evaluate_suite(
    *,
    label: str,
    pool: Any,
    cache: RedisCache | None,
    settings: Settings,
    cases: list[dict[str, Any]],
    retrieval_mode: Literal["hybrid", "vector_only"],
    top_k: int,
    use_cache: bool,
) -> dict[str, Any]:
    latencies_ms: list[float] = []
    tool_acc_hits = 0
    recall_hits = 0
    faithfulness_hits = 0
    cache_hits = 0
    per_case: list[dict[str, Any]] = []

    checkpointer = MemorySaver()

    for case in cases:
        t0 = time.perf_counter()
        if use_cache and cache is not None:
            cached = await cache.get_triage_response(
                case["alert_text"], case.get("service_hint")
            )
            if cached is not None:
                dt_ms = (time.perf_counter() - t0) * 1000.0
                latencies_ms.append(dt_ms)
                cache_hits += 1
                plan: dict[str, Any] = cached.get("remediation_plan") or {}
                trace = cached.get("tool_trace", [])
                tools_called = {t["tool"] for t in trace}
                tool_ok = {"query_service_state", "search_runbooks", "propose_remediation"}.issubset(tools_called)
                cited_rbs = {c.get("runbook_id") for c in plan.get("citations", [])}
                rb_ok = any(rb in cited_rbs for rb in case["expected_runbook_ids"])
                tool_acc_hits += int(tool_ok)
                recall_hits += int(rb_ok)
                faithfulness_hits += int(bool(plan.get("citations")) and rb_ok)
                per_case.append(
                    {
                        "id": case["id"],
                        "cache_hit": True,
                        "latency_ms": round(dt_ms, 2),
                        "tool_ok": tool_ok,
                        "recall_ok": rb_ok,
                        "faithful_ok": rb_ok,
                    }
                )
                continue

        embedder = EmbeddingService(settings=settings, cache=cache if use_cache else None)
        retriever = HybridRunbookRetriever(pool=pool, embedder=embedder)
        ctx = RunToolContext(
            pool=pool,
            retriever=retriever,
            retrieval_mode=retrieval_mode,
            top_k=top_k,
            use_cache=use_cache,
        )
        graph = build_triage_graph(settings=settings, ctx=ctx, checkpointer=checkpointer)
        try:
            state = await run_triage_until_interrupt(
                graph,
                run_id=str(uuid.uuid4()),
                alert_text=case["alert_text"],
                service_hint=case.get("service_hint"),
            )
        except Exception as exc:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            latencies_ms.append(dt_ms)
            print(f"[{label}] {case['id']} ERROR in {dt_ms / 1000:.1f}s: {exc}", flush=True)
            per_case.append(
                {
                    "id": case["id"],
                    "cache_hit": False,
                    "latency_ms": round(dt_ms, 2),
                    "tool_ok": False,
                    "recall_ok": False,
                    "faithful_ok": False,
                    "error": str(exc),
                }
            )
            continue
        dt_ms = (time.perf_counter() - t0) * 1000.0
        latencies_ms.append(dt_ms)

        trace = state.get("tool_trace", [])
        plan = state.get("proposed_plan")
        tools_called = {t["tool"] for t in trace}
        sql_ok = any(
            t["tool"] == "query_service_state" and "error" not in t.get("output", {})
            for t in trace
        )
        tool_ok = (
            {"query_service_state", "search_runbooks", "propose_remediation"}.issubset(tools_called)
            and sql_ok
            and plan is not None
        )

        retrieved_rbs = {ch.runbook_id for ch in ctx.retrieved_chunks.values()}
        recall_ok = any(rb in retrieved_rbs for rb in case["expected_runbook_ids"])
        grounded, rb_hit = _check_citation_faithfulness(plan, ctx, case["expected_runbook_ids"])
        faithful_ok = grounded and rb_hit

        tool_acc_hits += int(tool_ok)
        recall_hits += int(recall_ok)
        faithfulness_hits += int(faithful_ok)

        if use_cache and cache is not None and plan is not None:
            await cache.set_triage_response(
                case["alert_text"],
                {"tool_trace": trace, "remediation_plan": plan},
                service_hint=case.get("service_hint"),
            )

        print(
            f"[{label}] {case['id']} done in {dt_ms / 1000:.1f}s "
            f"(tool={tool_ok} recall={recall_ok} faithful={faithful_ok})",
            flush=True,
        )
        per_case.append(
            {
                "id": case["id"],
                "cache_hit": False,
                "latency_ms": round(dt_ms, 2),
                "tool_ok": tool_ok,
                "recall_ok": recall_ok,
                "faithful_ok": faithful_ok,
                "retrieved_rbs": sorted(retrieved_rbs),
            }
        )

    n = len(cases)
    return {
        "label": label,
        "cases": n,
        "tool_call_accuracy_pct": round((tool_acc_hits / n) * 100, 1),
        "retrieval_recall_pct": round((recall_hits / n) * 100, 1),
        "citation_faithfulness_pct": round((faithfulness_hits / n) * 100, 1),
        "cache_hit_rate_pct": round((cache_hits / n) * 100, 1),
        "p50_latency_ms": round(statistics.median(latencies_ms), 2),
        "p95_latency_ms": percentile(latencies_ms, 95),
        "details": per_case,
    }


async def run_comparison() -> dict[str, Any]:
    settings = get_settings()
    settings.configure_langsmith_env()
    cases = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))

    await ensure_pgvector_extension(settings.database_url)
    pool = create_db_pool(settings.database_url)
    await pool.open()
    cache = RedisCache(settings.redis_url)
    await cache.connect()

    try:
        await ensure_schema_and_seed(pool, settings)
        # Flush prior eval keys so cold vs warm cache measurements are clean
        await cache.flush_eval_keys()

        before = await evaluate_suite(
            label="Before (Vector-Only top_k=2, No Cache)",
            pool=pool,
            cache=None,
            settings=settings,
            cases=cases,
            retrieval_mode="vector_only",
            top_k=2,
            use_cache=False,
        )

        after_cold = await evaluate_suite(
            label="After (Hybrid RRF top_k=5, Cold Cache)",
            pool=pool,
            cache=cache,
            settings=settings,
            cases=cases,
            retrieval_mode="hybrid",
            top_k=5,
            use_cache=True,
        )

        after_warm = await evaluate_suite(
            label="After (Hybrid RRF top_k=5, Warm Redis Cache)",
            pool=pool,
            cache=cache,
            settings=settings,
            cases=cases,
            retrieval_mode="hybrid",
            top_k=5,
            use_cache=True,
        )
    finally:
        await cache.close()
        await pool.close()

    summary_results: list[dict[str, Any]] = [
        {k: v for k, v in r.items() if k != "details"}
        for r in (before, after_cold, after_warm)
    ]
    report = {
        "llm_mode": settings.effective_llm_mode,
        "llm_model": settings.gemini_model if settings.effective_llm_mode == "gemini" else "mock",
        "embedding_model": (
            settings.gemini_embedding_model if settings.effective_llm_mode == "gemini" else "deterministic-hash"
        ),
        "dataset_size": len(cases),
        "results": summary_results,
        "suites": [before, after_cold, after_warm],
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_file = RESULTS_DIR / "latest_eval.json"
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("\n=== RTA 20-Case Evaluation Comparison ===")
    print(
        f"LLM Mode: {report['llm_mode']} | Model: {report['llm_model']} | "
        f"Embeddings: {report['embedding_model']} | Cases: {len(cases)}"
    )
    header = f"{'Suite':<46} {'ToolAcc%':>8} {'Recall%':>8} {'Faithful%':>10} {'Cache%':>7} {'P50(ms)':>9} {'P95(ms)':>9}"
    print(header)
    print("-" * len(header))
    for r in summary_results:
        print(
            f"{r['label']!s:<46} "
            f"{float(r['tool_call_accuracy_pct']):>8.1f} "
            f"{float(r['retrieval_recall_pct']):>8.1f} "
            f"{float(r['citation_faithfulness_pct']):>10.1f} "
            f"{float(r['cache_hit_rate_pct']):>7.1f} "
            f"{float(r['p50_latency_ms']):>9.2f} "
            f"{float(r['p95_latency_ms']):>9.2f}"
        )
    print(f"\nSaved full evaluation report to: {out_file}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run RTA 20-case golden evaluation")
    parser.add_argument("--compare", action="store_true", help="Run before/after comparison")
    parser.parse_args()
    if sys.platform == "win32":
        asyncio.run(run_comparison(), loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(run_comparison())


if __name__ == "__main__":
    main()
