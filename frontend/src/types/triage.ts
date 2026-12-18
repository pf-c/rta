export type Severity = "P1" | "P2" | "P3";
export type RiskLevel = "low" | "medium" | "high";
export type TriageStatus =
  | "idle"
  | "running"
  | "awaiting_approval"
  | "approved"
  | "rejected"
  | "failed";

export interface Citation {
  runbook_id: string;
  chunk_id: string;
  title: string;
  section: string;
  quote: string;
  relevance_score: number;
}

export interface RemediationStep {
  step_number: number;
  action: string;
  command_or_check: string;
  risk_level: RiskLevel;
  rollback_plan: string;
}

export interface RemediationPlan {
  incident_summary: string;
  suspected_root_cause: string;
  severity: Severity;
  affected_service: string;
  recent_deployment_correlation?: string | null;
  remediation_steps: RemediationStep[];
  citations: Citation[];
  confidence: number;
}

export interface ToolEventEntry {
  id: string;
  tool: "query_service_state" | "search_runbooks" | "propose_remediation" | string;
  status: "running" | "done";
  input: Record<string, unknown>;
  output?: unknown;
  duration_ms?: number;
}

export interface SampleAlert {
  alert_id: string;
  service_name: string;
  severity: Severity;
  title: string;
  raw_payload: Record<string, unknown>;
  status: string;
  fired_at: string;
}

export interface RecentRun {
  run_id: string;
  alert_text: string;
  service_hint?: string | null;
  status: string;
  cache_hit: boolean;
  operator_decision?: string | null;
  operator_notes?: string | null;
  latency_ms?: number | null;
  remediation_plan?: RemediationPlan | null;
  created_at?: string | null;
  decided_at?: string | null;
}

export interface RunbookDetail {
  runbook_id: string;
  title: string;
  service_tags: string[];
  severity_tags: string[];
  source_path: string;
  raw_markdown: string;
  chunks: Array<{
    chunk_id: string;
    section: string;
    content: string;
  }>;
}

export interface HealthStatus {
  status: string;
  postgres: boolean;
  pgvector: boolean;
  redis: boolean;
  runbook_chunks: number;
  llm_mode: string;
  langsmith_enabled: boolean;
}
