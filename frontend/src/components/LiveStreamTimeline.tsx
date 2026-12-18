import { CheckCircle2, Database, FileSearch, Loader2, ShieldCheck, Zap } from "lucide-react";
import type { ToolEventEntry } from "../types/triage";

interface LiveStreamTimelineProps {
  toolEvents: ToolEventEntry[];
  cacheHit: boolean | null;
  latencyMs: number | null;
  statusMessage: string;
}

function ToolIcon({ name }: { name: string }) {
  if (name === "query_service_state") return <Database size={14} />;
  if (name === "search_runbooks") return <FileSearch size={14} />;
  return <ShieldCheck size={14} />;
}

function summarizeOutput(entry: ToolEventEntry): string {
  if (entry.output === undefined) return "Executing...";
  if (entry.tool === "query_service_state") {
    const out = entry.output as { sql?: string; row_count?: number; rows?: unknown[]; error?: string };
    if (out.error) return `Error: ${out.error}`;
    return `Returned ${out.row_count ?? 0} row(s):\n${JSON.stringify(out.rows ?? [], null, 2)}`;
  }
  if (entry.tool === "search_runbooks") {
    const chunks = Array.isArray(entry.output) ? entry.output : [];
    return chunks
      .map(
        (c: { chunk_id?: string; title?: string; section?: string; score?: number }) =>
          `• [${c.chunk_id}] ${c.title} — ${c.section} (RRF=${c.score})`
      )
      .join("\n");
  }
  return JSON.stringify(entry.output, null, 2);
}

export function LiveStreamTimeline({
  toolEvents,
  cacheHit,
  latencyMs,
  statusMessage,
}: LiveStreamTimelineProps) {
  return (
    <section className="card">
      <div className="card-title">
        <span>Live Agent Tool Stream</span>
        <div style={{ display: "flex", gap: 8 }}>
          {cacheHit !== null && (
            <span className={`pill ${cacheHit ? "ok" : "info"}`}>
              <Zap size={12} />
              {cacheHit ? "Redis Cache Hit" : "Cache Miss (Live Run)"}
            </span>
          )}
          {latencyMs !== null && <span className="pill">{latencyMs} ms</span>}
        </div>
      </div>

      {statusMessage && (
        <p style={{ margin: "0 0 12px", fontSize: "0.84rem", color: "var(--muted)" }}>
          {statusMessage}
        </p>
      )}

      {toolEvents.length === 0 ? (
        <p style={{ margin: 0, fontSize: "0.85rem", color: "var(--muted)" }}>
          Submit an alert to watch live read-only SQL queries, hybrid pgvector+FTS retrieval, and Pydantic plan validation stream in real time.
        </p>
      ) : (
        <div className="timeline">
          {toolEvents.map((ev) => (
            <div key={ev.id} className="tool-step">
              <div className="tool-header">
                <span className="tool-name" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                  <ToolIcon name={ev.tool} />
                  {ev.tool}
                </span>
                <span className={`pill ${ev.status === "done" ? "ok" : "warn"}`}>
                  {ev.status === "done" ? (
                    <>
                      <CheckCircle2 size={12} />
                      {ev.duration_ms !== undefined ? `${ev.duration_ms} ms` : "done"}
                    </>
                  ) : (
                    <>
                      <Loader2 size={12} /> running
                    </>
                  )}
                </span>
              </div>

              {ev.tool === "query_service_state" && typeof ev.input?.sql_query === "string" && (
                <div className="code-block" style={{ marginBottom: 6 }}>
                  {ev.input.sql_query}
                </div>
              )}

              {ev.tool === "search_runbooks" && typeof ev.input?.query === "string" && (
                <div className="code-block" style={{ marginBottom: 6 }}>
                  query="{ev.input.query}" service_hint="{String(ev.input.service_hint ?? "")}"
                </div>
              )}

              {ev.status === "done" && (
                <div className="code-block">{summarizeOutput(ev)}</div>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
