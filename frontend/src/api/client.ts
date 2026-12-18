import type {
  HealthStatus,
  RecentRun,
  RemediationPlan,
  RunbookDetail,
  SampleAlert,
} from "../types/triage";

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.replace(/\/$/, "") || "http://localhost:8000";

export interface StreamHandlers {
  onStatus?: (data: { run_id: string; phase: string; llm_mode?: string; message?: string }) => void;
  onCache?: (data: { hit: boolean; type?: string }) => void;
  onToolStart?: (data: { tool: string; input: Record<string, unknown> }) => void;
  onToolResult?: (data: {
    tool: string;
    input: Record<string, unknown>;
    output: unknown;
    duration_ms: number;
  }) => void;
  onProposal?: (data: { plan: RemediationPlan }) => void;
  onApprovalRequired?: (data: { run_id: string; status: string }) => void;
  onDone?: (data: {
    run_id: string;
    latency_ms: number;
    cache_hit: boolean;
    langsmith_url?: string | null;
  }) => void;
  onError?: (message: string) => void;
}

export async function fetchHealth(): Promise<HealthStatus> {
  const res = await fetch(`${API_BASE_URL}/health`);
  if (!res.ok) throw new Error(`Health check failed: ${res.status}`);
  return res.json();
}

export async function fetchIncidents(): Promise<{
  sample_alerts: SampleAlert[];
  recent_runs: RecentRun[];
}> {
  const res = await fetch(`${API_BASE_URL}/api/incidents`);
  if (!res.ok) throw new Error(`Failed to fetch incidents: ${res.status}`);
  return res.json();
}

export async function fetchRunbook(runbookId: string): Promise<RunbookDetail> {
  const res = await fetch(`${API_BASE_URL}/api/runbooks/${encodeURIComponent(runbookId)}`);
  if (!res.ok) throw new Error(`Failed to fetch runbook ${runbookId}`);
  return res.json();
}

export async function submitTriageDecision(
  runId: string,
  decision: "approved" | "rejected",
  operatorNotes: string
): Promise<{
  run_id: string;
  status: string;
  operator_decision: string;
  operator_notes: string;
  decided_at: string | null;
}> {
  const res = await fetch(`${API_BASE_URL}/triage/${encodeURIComponent(runId)}/decision`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision, operator_notes: operatorNotes }),
  });
  if (!res.ok) {
    const err = await res.text();
    throw new Error(err || `Decision request failed: ${res.status}`);
  }
  return res.json();
}

export async function streamTriage(
  payload: { alert_text: string; service_hint?: string | null; bypass_cache: boolean },
  handlers: StreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  const response = await fetch(`${API_BASE_URL}/triage`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(payload),
    signal,
  });

  if (!response.ok || !response.body) {
    throw new Error(`Triage stream failed (${response.status})`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const dispatchFrame = (frame: string) => {
    let eventName = "message";
    const dataLines: string[] = [];

    for (const rawLine of frame.split(/\r?\n/)) {
      if (rawLine.startsWith("event:")) {
        eventName = rawLine.slice(6).trim();
      } else if (rawLine.startsWith("data:")) {
        dataLines.push(rawLine.slice(5).trim());
      }
    }

    if (dataLines.length === 0) return;
    const rawData = dataLines.join("\n");
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(rawData);
    } catch {
      parsed = { raw: rawData };
    }

    switch (eventName) {
      case "status":
        handlers.onStatus?.(parsed as never);
        break;
      case "cache":
        handlers.onCache?.(parsed as never);
        break;
      case "tool_start":
        handlers.onToolStart?.(parsed as never);
        break;
      case "tool_result":
        handlers.onToolResult?.(parsed as never);
        break;
      case "proposal":
        handlers.onProposal?.(parsed as never);
        break;
      case "approval_required":
        handlers.onApprovalRequired?.(parsed as never);
        break;
      case "done":
        handlers.onDone?.(parsed as never);
        break;
      case "error":
        handlers.onError?.(String(parsed.message || "Unknown SSE error"));
        break;
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split(/\r?\n\r?\n/);
    buffer = frames.pop() ?? "";
    for (const frame of frames) {
      if (frame.trim()) dispatchFrame(frame);
    }
  }
  if (buffer.trim()) {
    dispatchFrame(buffer);
  }
}
