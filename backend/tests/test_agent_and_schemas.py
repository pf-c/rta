import json
from contextlib import asynccontextmanager
from typing import Any

import pytest
from app.agent.graph import (
    build_triage_graph,
    resume_triage_decision,
    run_triage_until_interrupt,
)
from app.agent.schemas import Citation, RemediationPlan, RemediationStep
from app.agent.tools import RunToolContext, build_agent_tools
from app.config import Settings
from app.rag.retriever import RetrievedChunk
from langgraph.checkpoint.memory import MemorySaver


class _FakeCursor:
    def __init__(self) -> None:
        self.description = [
            type("Col", (), {"name": "name"})(),
            type("Col", (), {"name": "version"})(),
        ]
        self.executed: list[tuple[str, Any]] = []
        self._rows = [
            {
                "service_id": "svc-gateway",
                "name": "api-gateway",
                "tier": "tier-0",
                "owner_team": "Edge Platform",
                "oncall_channel": "#sre-edge-oncall",
                "primary_db": None,
                "version": "v4.11.0",
                "commit_sha": "7c4e90b",
                "deployed_by": "alice.chen",
                "status": "degraded",
                "change_summary": "Updated Envoy upstream idle_timeout to 120s",
            }
        ]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def execute(self, sql: str, params: Any = None):
        self.executed.append((sql, params))

    async def fetchall(self):
        return self._rows


class _FakeConn:
    def __init__(self) -> None:
        self._cursor = _FakeCursor()
        self.autocommit = True
        self.rolled_back = False

    def cursor(self):
        return self._cursor

    async def set_autocommit(self, val: bool):
        self.autocommit = val

    async def rollback(self):
        self.rolled_back = True


class _FakePool:
    def __init__(self) -> None:
        self.conn = _FakeConn()

    @asynccontextmanager
    async def connection(self):
        yield self.conn


class _FakeRetriever:
    def __init__(self) -> None:
        self.queries: list[tuple[str, dict[str, Any]]] = []
        self._chunk = RetrievedChunk(
            chunk_id="RB-003#2",
            runbook_id="RB-003",
            title="API Gateway Upstream 502 Bad Gateway Spike",
            section="§3 Remediation Steps",
            service_tags=["api-gateway"],
            content="1. **Verify if a recent deploy correlates with the 502 onset**: Roll back via `kubectl rollout undo deployment/api-gateway -n prod`.",
            score=0.045,
            vector_score=0.82,
            fts_score=0.71,
        )

    async def search(self, query: str, **kwargs):
        self.queries.append((query, kwargs))
        return [self._chunk], False


@pytest.mark.asyncio
async def test_propose_remediation_rejects_ungrounded_citation():
    ctx = RunToolContext(pool=_FakePool(), retriever=_FakeRetriever())  # type: ignore[arg-type]
    ctx.retrieved_chunks["RB-003#2"] = RetrievedChunk(
        chunk_id="RB-003#2",
        runbook_id="RB-003",
        title="API Gateway Upstream 502 Bad Gateway Spike",
        section="§3 Remediation Steps",
        service_tags=["api-gateway"],
        content="Roll back via kubectl rollout undo deployment/api-gateway -n prod",
        score=0.045,
        vector_score=0.82,
        fts_score=0.71,
    )
    tools = {t.name: t for t in build_agent_tools(ctx)}
    bad_plan = RemediationPlan(
        incident_summary="502 spike on api-gateway",
        suspected_root_cause="Bad upstream timeout config",
        severity="P1",
        affected_service="api-gateway",
        remediation_steps=[
            RemediationStep(
                step_number=1,
                action="Roll back api-gateway",
                command_or_check="kubectl rollout undo deployment/api-gateway -n prod",
                risk_level="medium",
                rollback_plan="Re-apply release manifest",
            )
        ],
        citations=[
            Citation(
                runbook_id="RB-999",
                chunk_id="RB-999#0",
                title="Fabricated Runbook",
                section="§1",
                quote="This runbook does not exist in retrieved chunks.",
            )
        ],
        confidence=0.9,
    )
    resp = json.loads(await tools["propose_remediation"].ainvoke({"plan": bad_plan.model_dump()}))
    assert resp["accepted"] is False
    assert "not found" in resp["error"]


@pytest.mark.asyncio
async def test_langgraph_hitl_interrupt_and_resume():
    settings = Settings(llm_mode="mock", gemini_api_key="")
    ctx = RunToolContext(pool=_FakePool(), retriever=_FakeRetriever())  # type: ignore[arg-type]
    events: list[tuple[str, dict[str, Any]]] = []

    async def sink(name: str, payload: dict[str, Any]):
        events.append((name, payload))

    saver = MemorySaver()
    graph = build_triage_graph(
        settings, ctx, checkpointer=saver, force_mode="mock", event_sink=sink
    )

    state = await run_triage_until_interrupt(
        graph,
        run_id="11111111-1111-1111-1111-111111111111",
        alert_text="HTTP 502 spike on api-gateway after v4.11.0 deploy",
        service_hint="api-gateway",
    )

    assert "__interrupt__" in state
    assert state["proposed_plan"] is not None
    assert state["proposed_plan"]["affected_service"] == "api-gateway"
    assert state["proposed_plan"]["citations"][0]["runbook_id"] == "RB-003"
    assert [t["tool"] for t in state["tool_trace"]] == [
        "query_service_state",
        "search_runbooks",
        "propose_remediation",
    ]
    event_names = [e[0] for e in events]
    assert "tool_start" in event_names and "tool_result" in event_names

    resumed = await resume_triage_decision(
        graph,
        run_id="11111111-1111-1111-1111-111111111111",
        decision="approved",
        operator_notes="Approved rollback to v4.10.2",
    )
    assert resumed["human_decision"] == "approved"
    assert resumed["operator_notes"] == "Approved rollback to v4.10.2"
