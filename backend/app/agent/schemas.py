from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Citation(BaseModel):
    runbook_id: str = Field(..., description="Runbook identifier, e.g. RB-001")
    chunk_id: str = Field(..., description="Retrieved chunk identifier, e.g. RB-001#2")
    title: str = Field(..., description="Runbook title")
    section: str = Field(..., description="Cited section heading")
    quote: str = Field(..., min_length=10, description="Direct supporting excerpt from the chunk")
    relevance_score: float = Field(default=0.0, ge=0.0)


class RemediationStep(BaseModel):
    step_number: int = Field(..., ge=1)
    action: str = Field(..., min_length=5)
    command_or_check: str = Field(..., min_length=3)
    risk_level: Literal["low", "medium", "high"]
    rollback_plan: str = Field(..., min_length=5)


class RemediationPlan(BaseModel):
    incident_summary: str = Field(..., min_length=10)
    suspected_root_cause: str = Field(..., min_length=10)
    severity: Literal["P1", "P2", "P3"]
    affected_service: str = Field(..., min_length=2)
    recent_deployment_correlation: str | None = Field(
        default=None,
        description="Correlated deployment version/commit if a recent deploy is implicated",
    )
    remediation_steps: list[RemediationStep] = Field(..., min_length=1, max_length=6)
    citations: list[Citation] = Field(..., min_length=1)
    confidence: float = Field(..., ge=0.0, le=1.0)


class TriageRequest(BaseModel):
    alert_text: str = Field(..., min_length=5, max_length=4000)
    service_hint: str | None = Field(default=None, max_length=120)
    bypass_cache: bool = Field(default=False)


class DecisionRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    operator_notes: str = Field(default="", max_length=1000)
