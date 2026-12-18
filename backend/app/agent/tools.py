from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

from langchain_core.tools import tool
from psycopg_pool import AsyncConnectionPool

from app.agent.schemas import RemediationPlan
from app.agent.sql_guard import SQLValidationError, execute_readonly_sql
from app.rag.retriever import HybridRunbookRetriever, RetrievedChunk

DB_SCHEMA_SUMMARY = """
Available read-only PostgreSQL tables:
1. services(service_id, name, tier, owner_team, oncall_channel, primary_db, repo_url, slo_target, metadata)
2. deployments(deployment_id, service_id, version, commit_sha, deployed_by, deployed_at, status, change_summary)
3. alerts(alert_id, service_id, severity, title, raw_payload, status, fired_at)
""".strip()


@dataclass
class RunToolContext:
    pool: AsyncConnectionPool
    retriever: HybridRunbookRetriever
    retrieval_mode: Literal["hybrid", "vector_only"] = "hybrid"
    top_k: int = 5
    use_cache: bool = True
    retrieved_chunks: dict[str, RetrievedChunk] = field(default_factory=dict)
    embedding_cache_hits: int = 0
    service_rows: list[dict[str, Any]] = field(default_factory=list)
    proposed_plan: RemediationPlan | None = None


def build_agent_tools(ctx: RunToolContext) -> list[Any]:
    """Create the 3 strict LangGraph tools bound to this run's context."""

    @tool
    async def query_service_state(sql_query: str) -> str:
        """Execute a safe read-only SQL SELECT query against live service metadata.

        Schema:
        - services(service_id, name, tier, owner_team, oncall_channel, primary_db, repo_url, slo_target, metadata)
        - deployments(deployment_id, service_id, version, commit_sha, deployed_by, deployed_at, status, change_summary)
        - alerts(alert_id, service_id, severity, title, raw_payload, status, fired_at)

        Only single SELECT or WITH...SELECT statements are permitted. Always JOIN services when filtering by service name.
        """
        try:
            result = await execute_readonly_sql(ctx.pool, sql_query)
            ctx.service_rows.extend(result["rows"])
            return json.dumps(result)
        except SQLValidationError as exc:
            return json.dumps({"error": f"SQL validation rejected: {exc}", "rows": [], "row_count": 0})
        except Exception as exc:
            return json.dumps({"error": f"SQL execution error: {exc}", "rows": [], "row_count": 0})

    @tool
    async def search_runbooks(query: str, service_hint: str | None = None) -> str:
        """Search SRE engineering runbooks using hybrid pgvector semantic + PostgreSQL full-text search.

        Returns ranked runbook sections with chunk_id, runbook_id, title, section, score, and snippet content.
        Cite exact chunk_id and runbook_id values returned by this tool.
        """
        chunks, emb_hit = await ctx.retriever.search(
            query,
            service_hint=service_hint,
            top_k=ctx.top_k,
            mode=ctx.retrieval_mode,
            use_cache=ctx.use_cache,
        )
        if emb_hit:
            ctx.embedding_cache_hits += 1
        for chunk in chunks:
            ctx.retrieved_chunks[chunk.chunk_id] = chunk
        return json.dumps([c.to_dict() for c in chunks])

    @tool
    async def propose_remediation(plan: RemediationPlan) -> str:
        """Submit the final Pydantic-validated remediation plan for human operator approval.

        Every citation MUST reference a chunk_id or runbook_id retrieved via search_runbooks in this run.
        """
        if not ctx.retrieved_chunks:
            return json.dumps({
                "accepted": False,
                "error": "Must call search_runbooks before proposing remediation.",
            })

        valid_chunk_ids = set(ctx.retrieved_chunks.keys())
        valid_runbook_ids = {c.runbook_id for c in ctx.retrieved_chunks.values()}
        invalid = [
            c.chunk_id
            for c in plan.citations
            if c.chunk_id not in valid_chunk_ids and c.runbook_id not in valid_runbook_ids
        ]
        if invalid:
            return json.dumps({
                "accepted": False,
                "error": f"Citations {invalid} were not found in retrieved runbook chunks: {sorted(valid_chunk_ids)}",
            })

        # Normalize citation metadata from authoritative retrieved chunks when chunk_id matches
        normalized_citations = []
        for cit in plan.citations:
            chunk = ctx.retrieved_chunks.get(cit.chunk_id)
            if chunk is not None:
                normalized_citations.append(
                    cit.model_copy(
                        update={
                            "runbook_id": chunk.runbook_id,
                            "title": chunk.title,
                            "section": chunk.section,
                            "relevance_score": round(chunk.score, 4),
                        }
                    )
                )
            else:
                normalized_citations.append(cit)

        validated = plan.model_copy(update={"citations": normalized_citations})
        ctx.proposed_plan = validated
        return json.dumps({
            "accepted": True,
            "status": "awaiting_human_approval",
            "plan": validated.model_dump(),
        })

    return [query_service_state, search_runbooks, propose_remediation]
