import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, Cpu, Database, ShieldAlert } from "lucide-react";
import {
  fetchHealth,
  fetchIncidents,
  fetchRunbook,
  streamTriage,
  submitTriageDecision,
} from "./api/client";
import { AlertComposer } from "./components/AlertComposer";
import { LiveStreamTimeline } from "./components/LiveStreamTimeline";
import { RemediationCard } from "./components/RemediationCard";
import { RunbookDrawer } from "./components/RunbookDrawer";
import type {
  HealthStatus,
  RecentRun,
  RemediationPlan,
  RunbookDetail,
  SampleAlert,
  ToolEventEntry,
  TriageStatus,
} from "./types/triage";

export default function App() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [sampleAlerts, setSampleAlerts] = useState<SampleAlert[]>([]);
  const [recentRuns, setRecentRuns] = useState<RecentRun[]>([]);

  const [alertText, setAlertText] = useState(
    "P1 CRITICAL: orders-postgres-primary CPU > 94% for 8m; pg_stat_activity shows 68 active sequential scan queries on orders."
  );
  const [serviceHint, setServiceHint] = useState("orders-db-proxy");
  const [bypassCache, setBypassCache] = useState(false);

  const [runId, setRunId] = useState<string | null>(null);
  const [status, setStatus] = useState<TriageStatus>("idle");
  const [statusMessage, setStatusMessage] = useState("");
  const [cacheHit, setCacheHit] = useState<boolean | null>(null);
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [toolEvents, setToolEvents] = useState<ToolEventEntry[]>([]);
  const [plan, setPlan] = useState<RemediationPlan | null>(null);
  const [operatorNotes, setOperatorNotes] = useState("");
  const [decisionBusy, setDecisionBusy] = useState(false);
  const [langsmithUrl, setLangsmithUrl] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const [drawerRunbook, setDrawerRunbook] = useState<RunbookDetail | null>(null);
  const [highlightedChunk, setHighlightedChunk] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);

  const refreshMetadata = useCallback(async () => {
    try {
      const [h, inc] = await Promise.all([fetchHealth(), fetchIncidents()]);
      setHealth(h);
      setSampleAlerts(inc.sample_alerts);
      setRecentRuns(inc.recent_runs);
    } catch {
      // Backend might still be booting
    }
  }, []);

  useEffect(() => {
    void refreshMetadata();
  }, [refreshMetadata]);

  const handleRunTriage = async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setErrorBanner(null);
    setStatus("running");
    setStatusMessage("Connecting to triage SSE stream...");
    setRunId(null);
    setCacheHit(null);
    setLatencyMs(null);
    setToolEvents([]);
    setPlan(null);
    setOperatorNotes("");
    setLangsmithUrl(null);

    try {
      await streamTriage(
        {
          alert_text: alertText,
          service_hint: serviceHint || null,
          bypass_cache: bypassCache,
        },
        {
          onStatus: (data) => {
            setRunId(data.run_id);
            setStatusMessage(
              `Run ${data.run_id.slice(0, 8)} (${data.llm_mode ?? "auto"}) — ${data.message ?? data.phase}`
            );
          },
          onCache: (data) => {
            setCacheHit(data.hit);
          },
          onToolStart: (data) => {
            setToolEvents((prev) => [
              ...prev,
              {
                id: `${data.tool}-${prev.length}-${Date.now()}`,
                tool: data.tool,
                status: "running",
                input: data.input,
              },
            ]);
          },
          onToolResult: (data) => {
            setToolEvents((prev) => {
              const idx = [...prev]
                .reverse()
                .findIndex((e) => e.tool === data.tool && e.status === "running");
              if (idx === -1) {
                return [
                  ...prev,
                  {
                    id: `${data.tool}-${prev.length}`,
                    tool: data.tool,
                    status: "done",
                    input: data.input,
                    output: data.output,
                    duration_ms: data.duration_ms,
                  },
                ];
              }
              const realIdx = prev.length - 1 - idx;
              const copy = [...prev];
              copy[realIdx] = {
                ...copy[realIdx],
                status: "done",
                output: data.output,
                duration_ms: data.duration_ms,
              };
              return copy;
            });
          },
          onProposal: (data) => {
            setPlan(data.plan);
          },
          onApprovalRequired: (data) => {
            setRunId(data.run_id);
            setStatus("awaiting_approval");
            setStatusMessage("Paused at LangGraph HITL gate — awaiting operator approval.");
          },
          onDone: (data) => {
            setLatencyMs(data.latency_ms);
            setCacheHit(data.cache_hit);
            setLangsmithUrl(data.langsmith_url ?? null);
            void refreshMetadata();
          },
          onError: (msg) => {
            setStatus("failed");
            setErrorBanner(msg);
          },
        },
        controller.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setStatus("failed");
        setErrorBanner((err as Error).message);
      }
    }
  };

  const handleDecision = async (decision: "approved" | "rejected") => {
    if (!runId) return;
    setDecisionBusy(true);
    setErrorBanner(null);
    try {
      const res = await submitTriageDecision(runId, decision, operatorNotes);
      setStatus(res.status as TriageStatus);
      setStatusMessage(`Operator ${res.status} remediation plan.`);
      await refreshMetadata();
    } catch (err) {
      setErrorBanner((err as Error).message);
    } finally {
      setDecisionBusy(false);
    }
  };

  const handleInspectRunbook = async (runbookId: string, chunkId: string) => {
    try {
      const rb = await fetchRunbook(runbookId);
      setHighlightedChunk(chunkId);
      setDrawerRunbook(rb);
    } catch (err) {
      setErrorBanner((err as Error).message);
    }
  };

  const loadHistoryRun = (run: RecentRun) => {
    setRunId(run.run_id);
    setAlertText(run.alert_text);
    setServiceHint(run.service_hint ?? "");
    setCacheHit(run.cache_hit);
    setLatencyMs(run.latency_ms ?? null);
    setPlan(run.remediation_plan ?? null);
    setOperatorNotes(run.operator_notes ?? "");
    setStatus((run.status as TriageStatus) || "idle");
    setStatusMessage(`Loaded historical run ${run.run_id.slice(0, 8)} (${run.status})`);
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-icon">
            <ShieldAlert size={20} />
          </div>
          <div>
            <h1>Autonomous Incident &amp; Runbook Triage Copilot</h1>
            <p>LangGraph HITL · PostgreSQL + pgvector Hybrid RAG · Redis Cache · FastAPI SSE</p>
          </div>
        </div>

        <div className="status-pills">
          <span className={`pill ${health?.postgres ? "ok" : "danger"}`}>
            <Database size={12} />
            Postgres {health?.pgvector ? "+ pgvector" : ""}
          </span>
          <span className={`pill ${health?.redis ? "ok" : "warn"}`}>
            <Activity size={12} />
            Redis {health?.redis ? "Connected" : "Offline"}
          </span>
          <span className="pill info">
            <Cpu size={12} />
            Mode: {health?.llm_mode ?? "connecting"} · {health?.runbook_chunks ?? 0} chunks
          </span>
        </div>
      </header>

      {errorBanner && (
        <div
          className="card"
          style={{
            marginBottom: 16,
            borderColor: "rgba(239, 68, 68, 0.5)",
            background: "var(--red-dim)",
            color: "#fecaca",
          }}
        >
          <strong>Error:</strong> {errorBanner}
        </div>
      )}

      <div className="main-grid">
        <div>
          <AlertComposer
            alertText={alertText}
            onAlertTextChange={setAlertText}
            serviceHint={serviceHint}
            onServiceHintChange={setServiceHint}
            bypassCache={bypassCache}
            onBypassCacheChange={setBypassCache}
            isStreaming={status === "running"}
            sampleAlerts={sampleAlerts}
            onSubmit={handleRunTriage}
          />

          <section className="card">
            <div className="card-title">
              <span>Recent Triage Audit Log</span>
              <span className="pill">{recentRuns.length}</span>
            </div>
            {recentRuns.length === 0 ? (
              <p style={{ margin: 0, fontSize: "0.83rem", color: "var(--muted)" }}>
                No runs recorded yet.
              </p>
            ) : (
              recentRuns.slice(0, 8).map((r) => (
                <button
                  key={r.run_id}
                  type="button"
                  className="run-item"
                  onClick={() => loadHistoryRun(r)}
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 6,
                      marginBottom: 4,
                    }}
                  >
                    <span
                      className={`pill ${
                        r.status === "approved"
                          ? "ok"
                          : r.status === "rejected"
                          ? "danger"
                          : r.status === "awaiting_approval"
                          ? "warn"
                          : "info"
                      }`}
                    >
                      {r.status}
                    </span>
                    <span style={{ fontSize: "0.74rem", color: "var(--muted)" }}>
                      {r.cache_hit ? "cache hit · " : ""}
                      {r.latency_ms ?? "—"} ms
                    </span>
                  </div>
                  <div
                    style={{
                      fontSize: "0.8rem",
                      color: "#cbd5e1",
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {r.alert_text}
                  </div>
                </button>
              ))
            )}
          </section>
        </div>

        <div>
          <LiveStreamTimeline
            toolEvents={toolEvents}
            cacheHit={cacheHit}
            latencyMs={latencyMs}
            statusMessage={statusMessage}
          />

          <RemediationCard
            runId={runId}
            status={status}
            plan={plan}
            operatorNotes={operatorNotes}
            onOperatorNotesChange={setOperatorNotes}
            onInspectRunbook={handleInspectRunbook}
            onDecision={handleDecision}
            decisionBusy={decisionBusy}
            langsmithUrl={langsmithUrl}
          />
        </div>
      </div>

      <RunbookDrawer
        runbook={drawerRunbook}
        highlightedChunkId={highlightedChunk}
        onClose={() => setDrawerRunbook(null)}
      />
    </div>
  );
}
