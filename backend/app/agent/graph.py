from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Callable
from typing import Annotated, Any, Literal, TypedDict, cast

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt
from langsmith import traceable
from pydantic import ValidationError

from app.agent.schemas import Citation, RemediationPlan, RemediationStep
from app.agent.tools import DB_SCHEMA_SUMMARY, RunToolContext, build_agent_tools
from app.config import Settings

KNOWN_SERVICES = (
    "checkout-api",
    "auth-service",
    "orders-db-proxy",
    "api-gateway",
    "billing-worker",
    "search-indexer",
    "session-cache",
    "analytics-ingest",
    "webhook-relay",
    "notification-dispatcher",
)

SYSTEM_PROMPT = f"""You are an autonomous Principal SRE Incident & Runbook Triage Copilot.
When given a production alert, follow this strict 3-step workflow:
1. Call `query_service_state` with a safe read-only SQL SELECT query to inspect the affected service metadata, owner/oncall channel, recent deployments, and recent alerts.
2. Call `search_runbooks` with the key symptoms and service name to retrieve relevant SRE runbook sections.
3. Call `propose_remediation` with a structured RemediationPlan grounded strictly in the SQL facts and retrieved runbook chunks.

{DB_SCHEMA_SUMMARY}

Rules:
- Never fabricate runbook_id, chunk_id, deployment versions, or SQL facts.
- Always cite exact chunk_id and runbook_id values returned by `search_runbooks`.
- Include 1 to 6 concrete RemediationStep items (maximum 6), with CLI/SQL commands and rollback plans in each step.
- After `propose_remediation` succeeds, stop calling tools so human approval can occur.
"""

_STEP_LINE_RE = re.compile(r"^\s*\d+\.\s+\*\*(.+?)\*\*[:\s]*(.*)$")
_BACKTICK_CMD_RE = re.compile(r"`([^`]{4,180})`")
_CODE_BLOCK_RE = re.compile(r"```(?:sql|bash|sh)?\n(.*?)```", re.DOTALL)


class TriageState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    run_id: str
    alert_text: str
    service_hint: str | None
    proposed_plan: dict[str, Any] | None
    human_decision: str | None
    operator_notes: str | None
    tool_trace: list[dict[str, Any]]
    iterations: int


def infer_service_name(alert_text: str, service_hint: str | None = None) -> str:
    if service_hint:
        low_hint = service_hint.strip().lower()
        for svc in KNOWN_SERVICES:
            if svc in low_hint:
                return svc
    low = alert_text.lower()
    for svc in KNOWN_SERVICES:
        if svc in low:
            return svc
    # Keyword heuristics if service name wasn't explicitly written in raw alert
    if any(k in low for k in ("pgbouncer", "postgres", "rds", "wal", "pg_stat", "deadlock", "replica", "lock")):
        return "orders-db-proxy"
    if any(k in low for k in ("jwks", "jwt", "401", "403", "invalid_signature", "kid")):
        return "auth-service"
    if any(k in low for k in ("502", "504", "429", "envoy", "x509", "certificate", "tls", "coredns", "dns")):
        return "api-gateway"
    if any(k in low for k in ("redis", "maxmemory", "evicted_keys", "stampede")):
        return "session-cache"
    if any(k in low for k in ("oomkilled", "137", "heap", "search-indexer")):
        return "search-indexer"
    if any(k in low for k in ("kafka", "consumer group", "rebalance", "partition")):
        return "analytics-ingest"
    if any(k in low for k in ("webhook", "dlq", "tenant endpoint")):
        return "webhook-relay"
    if any(k in low for k in ("circuit breaker", "payment", "503", "checkout")):
        return "checkout-api"
    if any(k in low for k in ("password authentication", "secret rotation", "billing")):
        return "billing-worker"
    return "checkout-api"


def _infer_severity(alert_text: str) -> Literal["P1", "P2", "P3"]:
    low = alert_text.lower()
    if any(k in low for k in ("p1", "critical", "502", "401", "94%", "95%", "oom", "expired", "password authentication", "exhaust")):
        return "P1"
    if any(k in low for k in ("p2", "warning", "lag", "oomkilled", "504", "replica", "429")):
        return "P2"
    return "P3"


def _extract_steps_from_chunks(chunks: list[dict[str, Any]], service_name: str) -> list[RemediationStep]:
    """Extract grounded remediation steps & commands from retrieved runbook chunks."""
    steps: list[RemediationStep] = []
    remediation_chunks = [c for c in chunks if "Remediation" in c.get("section", "")]
    source_chunks = remediation_chunks or chunks

    for chunk in source_chunks[:2]:
        content = chunk.get("content", "")
        for line in content.splitlines():
            m = _STEP_LINE_RE.match(line)
            if not m:
                continue
            action_title = m.group(1).strip()
            detail = m.group(2).strip()
            cmd_match = _BACKTICK_CMD_RE.search(detail)
            cmd = cmd_match.group(1) if cmd_match else f"kubectl logs -n prod deploy/{service_name} --tail=100"
            risk: Literal["low", "medium", "high"] = "low"
            if any(w in (action_title + detail).lower() for w in ("terminate", "drop", "undo", "roll back", "rollback", "restart", "delete")):
                risk = "medium"
            if any(w in (action_title + detail).lower() for w in ("pg_terminate_backend", "pg_drop_replication_slot")):
                risk = "high"
            steps.append(
                RemediationStep(
                    step_number=len(steps) + 1,
                    action=f"{action_title}: {detail[:160]}" if detail else action_title,
                    command_or_check=cmd,
                    risk_level=risk,
                    rollback_plan="Verify service SLO recovery in Prometheus/Grafana; revert change or re-scale replicas if error rate rises.",
                )
            )
            if len(steps) >= 3:
                return steps

    if not steps and chunks:
        top = chunks[0]
        code_m = _CODE_BLOCK_RE.search(top.get("content", ""))
        cmd = code_m.group(1).strip().splitlines()[0][:180] if code_m else f"kubectl describe deploy/{service_name} -n prod"
        steps.append(
            RemediationStep(
                step_number=1,
                action=f"Follow {top['runbook_id']} ({top['section']}) diagnostics and mitigation for {service_name}.",
                command_or_check=cmd,
                risk_level="medium",
                rollback_plan=f"Escalate to owning team channel and roll back recent deployment on {service_name} if symptoms persist.",
            )
        )
    return steps


def _build_mock_plan(
    alert_text: str,
    service_name: str,
    sql_payload: dict[str, Any] | None,
    retrieved_chunks: list[dict[str, Any]],
) -> RemediationPlan:
    rows = (sql_payload or {}).get("rows", [])
    dep_corr: str | None = None
    for row in rows:
        if row.get("version"):
            dep_corr = (
                f"{row.get('name', service_name)} {row['version']} "
                f"({row.get('status', 'unknown')}) by {row.get('deployed_by', 'unknown')}: "
                f"{row.get('change_summary', '')}"
            )
            break

    # Pick unique runbook citations prioritizing Remediation/Detection sections
    citations: list[Citation] = []
    seen_rb: set[str] = set()
    for ch in retrieved_chunks:
        rb = ch["runbook_id"]
        if rb in seen_rb and len(citations) >= 1:
            continue
        seen_rb.add(rb)
        lines = [ln.strip() for ln in ch["content"].splitlines() if ln.strip() and not ln.startswith("[")]
        quote = " ".join(lines)[:240]
        if len(quote) < 12:
            quote = ch["content"][:240]
        citations.append(
            Citation(
                runbook_id=rb,
                chunk_id=ch["chunk_id"],
                title=ch["title"],
                section=ch["section"],
                quote=quote,
                relevance_score=float(ch.get("score", 0.0)),
            )
        )
        if len(citations) >= 3:
            break

    top_title = retrieved_chunks[0]["title"] if retrieved_chunks else "Service Degradation"
    top_rb = retrieved_chunks[0]["runbook_id"] if retrieved_chunks else "RB-001"
    root_cause = f"Alert matches {top_rb} ({top_title}) affecting {service_name}."
    if dep_corr:
        root_cause += f" Correlated with recent deployment: {dep_corr}"

    steps = _extract_steps_from_chunks(retrieved_chunks, service_name)
    return RemediationPlan(
        incident_summary=f"[{_infer_severity(alert_text)}] {service_name}: {alert_text.strip()[:220]}",
        suspected_root_cause=root_cause,
        severity=_infer_severity(alert_text),
        affected_service=service_name,
        recent_deployment_correlation=dep_corr,
        remediation_steps=steps,
        citations=citations,
        confidence=0.88 if retrieved_chunks else 0.55,
    )


def build_triage_graph(
    settings: Settings,
    ctx: RunToolContext,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
    force_mode: Literal["gemini", "mock"] | None = None,
    event_sink: Callable[[str, dict[str, Any]], Any] | None = None,
):
    """Build the compiled LangGraph HITL triage workflow."""
    mode = force_mode or settings.effective_llm_mode
    tools = build_agent_tools(ctx)
    tools_by_name = {t.name: t for t in tools}

    llm_with_tools = None
    if mode == "gemini":
        llm = ChatGoogleGenerativeAI(
            model=settings.gemini_model,
            api_key=settings.gemini_api_key,
            # Gemini Helium ignores/deprecates custom sampling params; None avoids the 0.7 default
            temperature=None,
        )
        llm_with_tools = llm.bind_tools(tools)

    async def agent_node(state: TriageState) -> dict[str, Any]:
        iters = state.get("iterations", 0) + 1
        messages = state["messages"]

        if llm_with_tools is not None:
            prompt_messages = [SystemMessage(content=SYSTEM_PROMPT), *messages]
            response = await llm_with_tools.ainvoke(prompt_messages)
            return {"messages": [response], "iterations": iters}

        # Deterministic mock tool-calling driver exercising all 3 real tools
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        svc_name = infer_service_name(state["alert_text"], state.get("service_hint"))

        if len(tool_msgs) == 0:
            sql = (
                "SELECT s.service_id, s.name, s.tier, s.owner_team, s.oncall_channel, "
                "s.primary_db, d.version, d.commit_sha, d.deployed_by, d.deployed_at, "
                "d.status, d.change_summary "
                "FROM services s "
                "LEFT JOIN deployments d ON s.service_id = d.service_id "
                f"WHERE s.name = '{svc_name}' "
                "ORDER BY d.deployed_at DESC LIMIT 5"
            )
            msg = AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": f"call_{uuid.uuid4().hex[:10]}",
                        "name": "query_service_state",
                        "args": {"sql_query": sql},
                    }
                ],
            )
            return {"messages": [msg], "iterations": iters}

        if len(tool_msgs) == 1:
            msg = AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": f"call_{uuid.uuid4().hex[:10]}",
                        "name": "search_runbooks",
                        "args": {
                            "query": f"{state['alert_text']} {svc_name} remediation",
                            "service_hint": svc_name,
                        },
                    }
                ],
            )
            return {"messages": [msg], "iterations": iters}

        if ctx.proposed_plan is None:
            raw_sql_msg = tool_msgs[0].content if len(tool_msgs) >= 1 else "{}"
            raw_rag_msg = tool_msgs[1].content if len(tool_msgs) >= 2 else "[]"
            sql_payload = json.loads(raw_sql_msg if isinstance(raw_sql_msg, str) else json.dumps(raw_sql_msg))
            rag_chunks = json.loads(raw_rag_msg if isinstance(raw_rag_msg, str) else json.dumps(raw_rag_msg))
            plan = _build_mock_plan(state["alert_text"], svc_name, sql_payload, rag_chunks)
            msg = AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": f"call_{uuid.uuid4().hex[:10]}",
                        "name": "propose_remediation",
                        "args": {"plan": plan.model_dump()},
                    }
                ],
            )
            return {"messages": [msg], "iterations": iters}

        return {
            "messages": [
                AIMessage(content="Remediation plan submitted and awaiting human approval.")
            ],
            "iterations": iters,
        }

    async def tools_node(state: TriageState) -> dict[str, Any]:
        last = state["messages"][-1]
        tool_calls = getattr(last, "tool_calls", []) or []
        out_messages: list[ToolMessage] = []
        trace_entries = list(state.get("tool_trace") or [])

        for tc in tool_calls:
            name = tc["name"]
            args = tc.get("args", {})
            if event_sink is not None:
                maybe = event_sink("tool_start", {"tool": name, "input": args})
                if hasattr(maybe, "__await__"):
                    await maybe

            t0 = time.perf_counter()
            tool_fn = tools_by_name.get(name)
            if tool_fn is not None:
                try:
                    raw_result = await tool_fn.ainvoke(args)
                except ValidationError as exc:
                    raw_result = json.dumps(
                        {
                            "accepted": False,
                            "error": f"Schema validation failed for {name}: {exc.errors()}",
                        }
                    )
            else:
                raw_result = json.dumps({"error": f"Unknown tool: {name}"})
            duration_ms = round((time.perf_counter() - t0) * 1000, 2)

            try:
                parsed_output = json.loads(raw_result) if isinstance(raw_result, str) else raw_result
            except (json.JSONDecodeError, TypeError):
                parsed_output = raw_result

            entry = {
                "tool": name,
                "input": args,
                "output": parsed_output,
                "duration_ms": duration_ms,
            }
            trace_entries.append(entry)

            if event_sink is not None:
                maybe = event_sink("tool_result", entry)
                if hasattr(maybe, "__await__"):
                    await maybe

            out_messages.append(
                ToolMessage(
                    content=raw_result if isinstance(raw_result, str) else json.dumps(raw_result),
                    tool_call_id=tc["id"],
                    name=name,
                )
            )

        plan_dict = ctx.proposed_plan.model_dump() if ctx.proposed_plan else state.get("proposed_plan")
        return {
            "messages": out_messages,
            "tool_trace": trace_entries,
            "proposed_plan": plan_dict,
        }

    async def human_approval_node(state: TriageState) -> dict[str, Any]:
        """Pause LangGraph execution via interrupt() until operator approves or rejects."""
        decision_payload = interrupt(
            {
                "run_id": state["run_id"],
                "status": "awaiting_approval",
                "plan": state.get("proposed_plan"),
            }
        )
        decision = "approved"
        notes = ""
        if isinstance(decision_payload, dict):
            decision = str(decision_payload.get("decision", "approved"))
            notes = str(decision_payload.get("operator_notes", ""))
        return {
            "human_decision": decision,
            "operator_notes": notes,
        }

    async def finalize_node(state: TriageState) -> dict[str, Any]:
        decision = state.get("human_decision") or "rejected"
        notes = state.get("operator_notes") or ""
        return {
            "messages": [
                AIMessage(
                    content=f"Incident triage finalized with operator decision='{decision}'. Notes: {notes}"
                )
            ]
        }

    def route_after_agent(state: TriageState) -> str:
        last = state["messages"][-1]
        tool_calls = getattr(last, "tool_calls", None)
        if tool_calls and state.get("iterations", 0) < 8:
            return "tools"
        if state.get("proposed_plan") is not None:
            return "human_approval"
        return END

    def route_after_tools(state: TriageState) -> str:
        if state.get("proposed_plan") is not None or ctx.proposed_plan is not None:
            return "human_approval"
        return "agent"

    builder: Any = StateGraph(cast(Any, TriageState))
    builder.add_node("agent", agent_node)
    builder.add_node("tools", tools_node)
    builder.add_node("human_approval", human_approval_node)
    builder.add_node("finalize", finalize_node)

    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "human_approval": "human_approval", END: END})
    builder.add_conditional_edges("tools", route_after_tools, {"human_approval": "human_approval", "agent": "agent"})
    builder.add_edge("human_approval", "finalize")
    builder.add_edge("finalize", END)

    saver = checkpointer or MemorySaver()
    return builder.compile(checkpointer=saver)


@traceable(name="rta_triage_run", run_type="chain")
async def run_triage_until_interrupt(
    graph: Any,
    *,
    run_id: str,
    alert_text: str,
    service_hint: str | None = None,
) -> dict[str, Any]:
    config = {"configurable": {"thread_id": run_id}, "metadata": {"run_id": run_id}}
    initial_state: TriageState = {
        "messages": [HumanMessage(content=alert_text)],
        "run_id": run_id,
        "alert_text": alert_text,
        "service_hint": service_hint,
        "proposed_plan": None,
        "human_decision": None,
        "operator_notes": None,
        "tool_trace": [],
        "iterations": 0,
    }
    return await graph.ainvoke(initial_state, config=config)


async def resume_triage_decision(
    graph: Any,
    *,
    run_id: str,
    decision: Literal["approved", "rejected"],
    operator_notes: str = "",
) -> dict[str, Any]:
    config = {"configurable": {"thread_id": run_id}}
    return await graph.ainvoke(
        Command(resume={"decision": decision, "operator_notes": operator_notes}),
        config=config,
    )
