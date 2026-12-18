import { X } from "lucide-react";
import type { RunbookDetail } from "../types/triage";

interface RunbookDrawerProps {
  runbook: RunbookDetail | null;
  highlightedChunkId: string | null;
  onClose: () => void;
}

export function RunbookDrawer({
  runbook,
  highlightedChunkId,
  onClose,
}: RunbookDrawerProps) {
  if (!runbook) return null;

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer-panel" onClick={(e) => e.stopPropagation()}>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-start",
            gap: 12,
            marginBottom: 14,
          }}
        >
          <div>
            <span className="pill info">{runbook.runbook_id}</span>
            <h2 style={{ margin: "8px 0 4px", fontSize: "1.1rem" }}>{runbook.title}</h2>
            <div style={{ fontSize: "0.8rem", color: "var(--muted)" }}>
              Services: {runbook.service_tags.join(", ")} · File: {runbook.source_path}
            </div>
          </div>
          <button type="button" className="chip-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        {runbook.chunks.map((chunk) => {
          const isTarget = chunk.chunk_id === highlightedChunkId;
          return (
            <div
              key={chunk.chunk_id}
              className="step-card"
              style={
                isTarget
                  ? {
                      borderColor: "var(--accent)",
                      background: "rgba(56, 189, 248, 0.08)",
                    }
                  : undefined
              }
            >
              <div className="step-head">
                <strong style={{ fontSize: "0.88rem", color: isTarget ? "var(--accent)" : undefined }}>
                  {chunk.section}
                </strong>
                <span className="pill">{chunk.chunk_id}</span>
              </div>
              <pre className="code-block" style={{ margin: 0 }}>
                {chunk.content}
              </pre>
            </div>
          );
        })}
      </aside>
    </div>
  );
}
