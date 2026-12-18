from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncGenerator
from contextlib import suppress
from typing import Any

import psycopg
from fastapi import APIRouter, HTTPException, Request
from sse_starlette.sse import EventSourceResponse

from app.agent.graph import (
    build_triage_graph,
    resume_triage_decision,
    run_triage_until_interrupt,
)
from app.agent.schemas import DecisionRequest, TriageRequest
from app.agent.tools import RunToolContext
from app.rag.chunker import load_all_runbooks
from app.rag.embeddings import EmbeddingService
from app.rag.retriever import HybridRunbookRetriever

router = APIRouter()


def _sse_payload(event: str, data: dict[str, Any]) -> dict[str, str]:
    return {"event": event, "data": json.dumps(data, default=str)}


@router.get("/health")
async def health_check(request: Request) -> dict[str, Any]:
    pool = request.app.state.pool
    cache = request.app.state.cache
    settings = request.app.state.settings

    db_ok = False
    pgvector_ok = False
    chunk_count = 0
    try:
        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("SELECT 1 AS ok")
            db_ok = True
            await cur.execute(
                "SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'vector') AS has_vec"
            )
            row = await cur.fetchone()
            pgvector_ok = bool(row and row["has_vec"])
            await cur.execute("SELECT COUNT(*) AS cnt FROM runbook_chunks")
            cnt_row = await cur.fetchone()
            chunk_count = int(cnt_row["cnt"]) if cnt_row is not None else 0
    except (psycopg.Error, OSError, RuntimeError):
        db_ok = False

    redis_ok = await cache.ping()
    status = "healthy" if (db_ok and pgvector_ok) else "degraded"
    return {
        "status": status,
        "postgres": db_ok,
        "pgvector": pgvector_ok,
        "redis": redis_ok,
        "runbook_chunks": chunk_count,
        "llm_mode": settings.effective_llm_mode,
        "langsmith_enabled": bool(settings.effective_langsmith_key),
    }


@router.post("/triage")
@router.post("/api/triage")
async def stream_triage(payload: TriageRequest, request: Request) -> EventSourceResponse:
    settings = request.app.state.settings
    pool = request.app.state.pool
    cache = request.app.state.cache
    checkpointer = request.app.state.checkpointer

    run_id = str(uuid.uuid4())

    async def event_generator() -> AsyncGenerator[dict[str, str]]:
        t_start = time.perf_counter()

        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                    INSERT INTO triage_runs (run_id, alert_text, service_hint, status)
                    VALUES (%s, %s, %s, 'running')
                    """,
                (run_id, payload.alert_text, payload.service_hint),
            )

        yield _sse_payload(
            "status",
            {
                "run_id": run_id,
                "phase": "started",
                "llm_mode": settings.effective_llm_mode,
                "message": "Initialized incident triage run",
            },
        )

        # 1. Check normalized Redis triage cache unless bypassed
        cached = None
        if not payload.bypass_cache:
            cached = await cache.get_triage_response(
                payload.alert_text, payload.service_hint
            )

        if isinstance(cached, dict):
            yield _sse_payload(
                "cache",
                {"hit": True, "type": "triage_response", "embedding_hits": 0},
            )
            cached_traces: list[dict[str, Any]] = cached.get("tool_trace") or []
            for trace in cached_traces:
                yield _sse_payload(
                    "tool_start",
                    {"tool": trace["tool"], "input": trace.get("input", {})},
                )
                yield _sse_payload("tool_result", trace)

            plan = cached.get("remediation_plan")
            if plan:
                yield _sse_payload("proposal", {"plan": plan})

            latency_ms = max(1, int((time.perf_counter() - t_start) * 1000))
            async with pool.connection() as conn, conn.cursor() as cur:
                await cur.execute(
                    """
                        UPDATE triage_runs
                        SET status = 'awaiting_approval',
                            cache_hit = TRUE,
                            tool_trace = %s::jsonb,
                            remediation_plan = %s::jsonb,
                            latency_ms = %s
                        WHERE run_id = %s
                        """,
                    (
                        json.dumps(cached_traces),
                        json.dumps(plan),
                        latency_ms,
                        run_id,
                    ),
                )

            yield _sse_payload(
                "approval_required",
                {"run_id": run_id, "status": "awaiting_approval"},
            )
            yield _sse_payload(
                "done",
                {
                    "run_id": run_id,
                    "latency_ms": latency_ms,
                    "cache_hit": True,
                    "langsmith_url": cached.get("langsmith_url"),
                },
            )
            return

        yield _sse_payload(
            "cache",
            {"hit": False, "type": "triage_response", "embedding_hits": 0},
        )

        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def sink(event_name: str, data: dict[str, Any]) -> None:
            await queue.put((event_name, data))

        embedder = EmbeddingService(settings=settings, cache=cache)
        retriever = HybridRunbookRetriever(pool=pool, embedder=embedder)
        ctx = RunToolContext(
            pool=pool,
            retriever=retriever,
            retrieval_mode="hybrid",
            top_k=5,
            use_cache=not payload.bypass_cache,
        )
        graph = build_triage_graph(
            settings=settings,
            ctx=ctx,
            checkpointer=checkpointer,
            event_sink=sink,
        )

        result_holder: dict[str, Any] = {}
        error_holder: dict[str, str] = {}

        async def _run_graph() -> None:
            try:
                res = await run_triage_until_interrupt(
                    graph,
                    run_id=run_id,
                    alert_text=payload.alert_text,
                    service_hint=payload.service_hint,
                )
                result_holder["state"] = res
            except Exception as exc:
                error_holder["error"] = str(exc)
            finally:
                await queue.put(None)

        task = asyncio.create_task(_run_graph())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                ev_name, ev_data = item
                yield _sse_payload(ev_name, ev_data)
            await task
        except asyncio.CancelledError:
            task.cancel()
            with suppress(Exception):
                await task
            raise

        if "error" in error_holder:
            async with pool.connection() as conn, conn.cursor() as cur:
                await cur.execute(
                    "UPDATE triage_runs SET status = 'failed' WHERE run_id = %s",
                    (run_id,),
                )
            yield _sse_payload("error", {"message": error_holder["error"]})
            return

        state = result_holder.get("state", {})
        plan = state.get("proposed_plan") or (
            ctx.proposed_plan.model_dump() if ctx.proposed_plan else None
        )
        tool_trace = state.get("tool_trace", [])
        latency_ms = max(1, int((time.perf_counter() - t_start) * 1000))

        langsmith_url: str | None = None
        if settings.effective_langsmith_key:
            langsmith_url = (
                f"https://smith.langchain.com/o/default/projects/p/{settings.langchain_project}"
            )

        if plan is not None:
            yield _sse_payload("proposal", {"plan": plan})
            await cache.set_triage_response(
                payload.alert_text,
                {
                    "tool_trace": tool_trace,
                    "remediation_plan": plan,
                    "langsmith_url": langsmith_url,
                },
                service_hint=payload.service_hint,
            )

        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                    UPDATE triage_runs
                    SET status = 'awaiting_approval',
                        cache_hit = FALSE,
                        tool_trace = %s::jsonb,
                        remediation_plan = %s::jsonb,
                        latency_ms = %s,
                        langsmith_url = %s
                    WHERE run_id = %s
                    """,
                (
                    json.dumps(tool_trace, default=str),
                    json.dumps(plan, default=str) if plan else None,
                    latency_ms,
                    langsmith_url,
                    run_id,
                ),
            )

        yield _sse_payload(
            "approval_required",
            {"run_id": run_id, "status": "awaiting_approval"},
        )
        yield _sse_payload(
            "done",
            {
                "run_id": run_id,
                "latency_ms": latency_ms,
                "cache_hit": False,
                "embedding_cache_hits": ctx.embedding_cache_hits,
                "langsmith_url": langsmith_url,
            },
        )

    return EventSourceResponse(event_generator())


@router.post("/triage/{run_id}/decision")
@router.post("/api/triage/{run_id}/decision")
async def submit_decision(
    run_id: str, body: DecisionRequest, request: Request
) -> dict[str, Any]:
    settings = request.app.state.settings
    pool = request.app.state.pool
    cache = request.app.state.cache
    checkpointer = request.app.state.checkpointer

    try:
        uuid.UUID(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid run_id UUID") from exc

    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT run_id, status, cache_hit FROM triage_runs WHERE run_id = %s",
            (run_id,),
        )
        existing = await cur.fetchone()

    if existing is None:
        raise HTTPException(status_code=404, detail="Triage run not found")

    # Resume LangGraph interrupt when a checkpoint exists (non-cached live runs)
    if not existing["cache_hit"]:
        embedder = EmbeddingService(settings=settings, cache=cache)
        retriever = HybridRunbookRetriever(pool=pool, embedder=embedder)
        ctx = RunToolContext(pool=pool, retriever=retriever)
        graph = build_triage_graph(
            settings=settings,
            ctx=ctx,
            checkpointer=checkpointer,
        )
        with suppress(Exception):
            await resume_triage_decision(
                graph,
                run_id=run_id,
                decision=body.decision,
                operator_notes=body.operator_notes,
            )

    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(
            """
                UPDATE triage_runs
                SET status = %s,
                    operator_decision = %s,
                    operator_notes = %s,
                    decided_at = NOW()
                WHERE run_id = %s
                RETURNING run_id, status, operator_decision, operator_notes, decided_at
                """,
            (body.decision, body.decision, body.operator_notes, run_id),
        )
        updated = await cur.fetchone()

    if updated is None:
        raise HTTPException(status_code=500, detail="Failed to update triage run")

    return {
        "run_id": str(updated["run_id"]),
        "status": updated["status"],
        "operator_decision": updated["operator_decision"],
        "operator_notes": updated["operator_notes"],
        "decided_at": updated["decided_at"].isoformat() if updated["decided_at"] else None,
    }


@router.get("/api/incidents")
async def list_incidents(request: Request) -> dict[str, Any]:
    pool = request.app.state.pool
    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(
            """
                SELECT a.alert_id, s.name AS service_name, a.severity, a.title,
                       a.raw_payload, a.status, a.fired_at
                FROM alerts a
                JOIN services s ON a.service_id = s.service_id
                ORDER BY a.fired_at DESC
                LIMIT 12
                """
        )
        sample_alerts = await cur.fetchall()

        await cur.execute(
            """
                SELECT run_id, alert_text, service_hint, status, cache_hit,
                       operator_decision, operator_notes, latency_ms,
                       remediation_plan, created_at, decided_at
                FROM triage_runs
                ORDER BY created_at DESC
                LIMIT 20
                """
        )
        recent_runs = await cur.fetchall()

    return {
        "sample_alerts": [
            {
                **row,
                "fired_at": row["fired_at"].isoformat() if row["fired_at"] else None,
            }
            for row in sample_alerts
        ],
        "recent_runs": [
            {
                **row,
                "run_id": str(row["run_id"]),
                "created_at": row["created_at"].isoformat() if row["created_at"] else None,
                "decided_at": row["decided_at"].isoformat() if row["decided_at"] else None,
            }
            for row in recent_runs
        ],
    }


@router.get("/api/incidents/{run_id}")
async def get_incident_run(run_id: str, request: Request) -> dict[str, Any]:
    pool = request.app.state.pool
    try:
        uuid.UUID(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid run_id UUID") from exc

    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT * FROM triage_runs WHERE run_id = %s", (run_id,)
        )
        row = await cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Triage run not found")
    return {
        **row,
        "run_id": str(row["run_id"]),
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        "decided_at": row["decided_at"].isoformat() if row["decided_at"] else None,
    }


@router.get("/api/runbooks")
async def list_runbooks(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    docs = load_all_runbooks(settings.runbooks_dir)
    return {
        "runbooks": [
            {
                "runbook_id": d.runbook_id,
                "title": d.title,
                "service_tags": d.service_tags,
                "severity_tags": d.severity_tags,
                "chunk_count": len(d.chunks),
            }
            for d in docs
        ]
    }


@router.get("/api/runbooks/{runbook_id}")
async def get_runbook(runbook_id: str, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    docs = load_all_runbooks(settings.runbooks_dir)
    target = next(
        (d for d in docs if d.runbook_id.lower() == runbook_id.strip().lower()),
        None,
    )
    if target is None:
        raise HTTPException(status_code=404, detail=f"Runbook {runbook_id} not found")
    return {
        "runbook_id": target.runbook_id,
        "title": target.title,
        "service_tags": target.service_tags,
        "severity_tags": target.severity_tags,
        "source_path": target.source_path,
        "raw_markdown": target.raw_markdown,
        "chunks": [
            {
                "chunk_id": c.chunk_id,
                "section": c.section,
                "content": c.content,
            }
            for c in target.chunks
        ],
    }
