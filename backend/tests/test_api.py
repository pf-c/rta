from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from app.api.routes import router
from app.config import Settings
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver


class _APIFakeCursor:
    def __init__(self, store: dict[str, Any]) -> None:
        self._store = store
        self.description: list[Any] = []
        self._rows: list[dict[str, Any]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def execute(self, sql: str, params: Any = None):
        low = sql.lower()
        if "pg_extension" in low:
            self._rows = [{"has_vec": True}]
        elif "select 1" in low:
            self._rows = [{"ok": 1}]
        elif "count(*) as cnt from runbook_chunks" in low:
            self._rows = [{"cnt": 72}]
        elif "insert into triage_runs" in low:
            assert params is not None
            run_id, alert_text, service_hint = params
            self._store[run_id] = {
                "run_id": run_id,
                "alert_text": alert_text,
                "service_hint": service_hint,
                "status": "running",
                "cache_hit": False,
                "operator_decision": None,
                "operator_notes": None,
                "created_at": datetime.now(UTC),
                "decided_at": None,
            }
            self._rows = []
        elif "update triage_runs" in low and "returning" in low:
            assert params is not None
            decision, op_decision, notes, run_id = params
            rec = self._store[run_id]
            rec["status"] = decision
            rec["operator_decision"] = op_decision
            rec["operator_notes"] = notes
            rec["decided_at"] = datetime.now(UTC)
            self._rows = [rec]
        elif "update triage_runs" in low:
            self._rows = []
        elif "from triage_runs where run_id" in low:
            assert params is not None
            run_id = params[0]
            rec = self._store.get(run_id)
            self._rows = [rec] if rec is not None else []
        elif "from runbook_chunks" in low:
            self._rows = [
                {
                    "chunk_id": "RB-001#2",
                    "runbook_id": "RB-001",
                    "title": "PostgreSQL High CPU & Runaway Queries",
                    "section": "§3 Remediation Steps",
                    "service_tags": ["orders-db-proxy"],
                    "content": "1. **Identify and terminate runaway read queries** via `SELECT pg_terminate_backend(<pid>);`.",
                    "vector_score": 0.91,
                    "fts_score": 0.85,
                    "rrf_score": 0.045,
                }
            ]
        else:
            self.description = [type("Col", (), {"name": "name"})()]
            self._rows = [
                {
                    "name": "orders-db-proxy",
                    "oncall_channel": "#sre-database-oncall",
                    "version": "v1.12.0",
                    "status": "succeeded",
                    "deployed_by": "dba-migration-runner",
                    "change_summary": "Online ALTER TABLE",
                }
            ]

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return self._rows


class _APIFakeConn:
    def __init__(self, store: dict[str, Any]) -> None:
        self._store = store
        self.autocommit = True
        self.rolled_back = False

    def cursor(self):
        return _APIFakeCursor(self._store)

    async def set_autocommit(self, val: bool):
        self.autocommit = val

    async def rollback(self):
        self.rolled_back = True


class _APIFakePool:
    def __init__(self) -> None:
        self.store: dict[str, Any] = {}

    @asynccontextmanager
    async def connection(self):
        yield _APIFakeConn(self.store)


class _APIFakeCache:
    def __init__(self) -> None:
        self.triage_cache: dict[str, dict[str, Any]] = {}
        self.emb_cache: dict[str, list[float]] = {}
        self.healthy = True

    async def ping(self) -> bool:
        return self.healthy

    async def get_embedding(self, text: str):
        return self.emb_cache.get(text.strip().lower())

    async def set_embedding(self, text: str, vec: list[float], ttl: int = 86400):
        _ = ttl
        self.emb_cache[text.strip().lower()] = vec

    async def get_triage_response(self, alert_text: str, service_hint=None):
        key = f"{service_hint or ''}::{alert_text.strip().lower()}"
        return self.triage_cache.get(key)

    async def set_triage_response(self, alert_text: str, payload, service_hint=None, ttl: int = 1800):
        _ = ttl
        key = f"{service_hint or ''}::{alert_text.strip().lower()}"
        self.triage_cache[key] = payload


def _build_test_app() -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(llm_mode="mock", gemini_api_key="")
    app.state.pool = _APIFakePool()
    app.state.cache = _APIFakeCache()
    app.state.checkpointer = MemorySaver()
    return app


def test_health_and_triage_sse_and_hitl_decision():
    app = _build_test_app()
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "healthy"
    assert health.json()["pgvector"] is True

    run_id = None
    events = []
    with client.stream(
        "POST",
        "/triage",
        json={"alert_text": "PostgreSQL CPU > 94% on orders-db-proxy"},
    ) as resp:
        assert resp.status_code == 200
        for line in resp.iter_lines():
            if line.startswith("event:"):
                events.append(line.split(":", 1)[1].strip())
            if line.startswith("data:") and '"run_id"' in line and run_id is None:
                import json

                data = json.loads(line.split(":", 1)[1].strip())
                run_id = data.get("run_id")

    assert isinstance(run_id, str)
    assert "status" in events
    assert "tool_start" in events
    assert "tool_result" in events
    assert "proposal" in events
    assert "approval_required" in events
    assert "done" in events

    dec = client.post(
        f"/triage/{run_id}/decision",
        json={"decision": "approved", "operator_notes": "Executing step 1"},
    )
    assert dec.status_code == 200
    assert dec.json()["status"] == "approved"
    assert dec.json()["operator_decision"] == "approved"
