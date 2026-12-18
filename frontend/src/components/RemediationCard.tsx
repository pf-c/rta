import { useState } from "react";
import { AlertTriangle, BookOpen, Check, GitCommit, X } from "lucide-react";
import type { RemediationPlan, TriageStatus } from "../types/triage";

interface RemediationCardProps {
  runId: string | null;
  status: TriageStatus;
  plan: RemediationPlan | null;
  operatorNotes: string;
  onOperatorNotesChange: (notes: string) => void;
  onInspectRunbook: (runbookId: string, chunkId: string) => void;
  onDecision: (decision: "approved" | "rejected") => Promise<void>;
  decisionBusy: boolean;
  langsmithUrl: string | null;
}

export function RemediationCard({
  runId,
  status,
  plan,
  operatorNotes,
  onOperatorNotesChange,
  onInspectRunbook,
  onDecision,
  decisionBusy,
  langsmithUrl,
}: RemediationCardProps) {
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);

  if (!plan) {
    return null;
  }

  const severityClass =
    plan.severity === "P1" ? "danger" : plan.severity === "P2" ? "warn" : "info";

  const copyCommand = async (cmd: string, idx: number) => {
    try {
      await navigator.clipboard.writeText(cmd);
      setCopiedIdx(idx);
      setTimeout(() => setCopiedIdx(null), 1400);
    } catch {
      // Clipboard may be unavailable in non-HTTPS contexts
    }
  };

  return (
    <section className="card">
      <div className="card-title">
        <span>Cited Remediation Plan</span>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <span className={`pill ${severityClass}`}>{plan.severity}</span>
          <span className="pill info">{plan.affected_service}</span>
          <span className="pill">Confidence {(plan.confidence * 100).toFixed(0)}%</span>
        </div>
      </div>

      <h3 style={{ margin: "0 0 8px", fontSize: "1.02rem" }}>{plan.incident_summary}</h3>
      <p style={{ margin: "0 0 12px", fontSize: "0.88rem", color: "#cbd5e1", lineHeight: 1.5 }}>
        <strong>Suspected Root Cause:</strong> {plan.suspected_root_cause}
      </p>

      {plan.recent_deployment_correlation && (
        <div
          style={{
            display: "flex",
            alignItems: "flex-start",
            gap: 8,
            padding: "10px 12px",
            borderRadius: 10,
            background: "var(--amber-dim)",
            border: "1px solid rgba(245, 158, 11, 0.35)",
            fontSize: "0.83rem",
            marginBottom: 14,
          }}
        >
          <GitCommit size={16} style={{ color: "var(--amber)", flexShrink: 0, marginTop: 2 }} />
          <div>
            <strong style={{ color: "var(--amber)" }}>Recent Deployment Correlation:</strong>{" "}
            {plan.recent_deployment_correlation}
          </div>
        </div>
      )}

      <div style={{ marginBottom: 14 }}>
        <div style={{ fontSize: "0.78rem", fontWeight: 700, color: "var(--muted)", marginBottom: 8 }}>
          REMEDIATION STEPS
        </div>
        {plan.remediation_steps.map((step) => (
          <div key={step.step_number} className="step-card">
            <div className="step-head">
              <strong style={{ fontSize: "0.9rem" }}>
                Step {step.step_number}: {step.action}
              </strong>
              <span
                className={`pill ${
                  step.risk_level === "high"
                    ? "danger"
                    : step.risk_level === "medium"
                    ? "warn"
                    : "ok"
                }`}
              >
                {step.risk_level} risk
              </span>
            </div>

            <div
              className="code-block"
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 10,
              }}
            >
              <span>{step.command_or_check}</span>
              <button
                type="button"
                className="chip-btn"
                onClick={() => copyCommand(step.command_or_check, step.step_number)}
              >
                {copiedIdx === step.step_number ? "Copied" : "Copy"}
              </button>
            </div>

            <div style={{ marginTop: 6, fontSize: "0.79rem", color: "var(--muted)" }}>
              <strong>Rollback:</strong> {step.rollback_plan}
            </div>
          </div>
        ))}
      </div>

      <div>
        <div style={{ fontSize: "0.78rem", fontWeight: 700, color: "var(--muted)", marginBottom: 6 }}>
          RUNBOOK CITATIONS (CLICK TO INSPECT SOURCE SNIPPET)
        </div>
        <div className="citation-grid">
          {plan.citations.map((cit) => (
            <button
              key={cit.chunk_id}
              type="button"
              className="citation-pill"
              onClick={() => onInspectRunbook(cit.runbook_id, cit.chunk_id)}
            >
              <BookOpen size={13} />
              {cit.runbook_id} · {cit.section}
            </button>
          ))}
        </div>
      </div>

      <div
        className={`hitl-box ${
          status === "approved"
            ? "resolved-approved"
            : status === "rejected"
            ? "resolved-rejected"
            : ""
        }`}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 8,
            marginBottom: 10,
          }}
        >
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: "0.9rem" }}>
            <AlertTriangle size={16} />
            Human-in-the-Loop Approval Gate
          </span>
          {runId && <span className="pill">run: {runId.slice(0, 8)}</span>}
        </div>

        {status === "awaiting_approval" ? (
          <>
            <input
              type="text"
              placeholder="Optional operator audit notes (e.g. Verified pg_stat_activity PID 4412, approving step 1)..."
              value={operatorNotes}
              onChange={(e) => onOperatorNotesChange(e.target.value)}
              style={{ marginBottom: 10 }}
            />
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <button
                type="button"
                className="btn btn-approve"
                disabled={decisionBusy}
                onClick={() => onDecision("approved")}
              >
                <Check size={15} />
                Approve Remediation
              </button>
              <button
                type="button"
                className="btn btn-reject"
                disabled={decisionBusy}
                onClick={() => onDecision("rejected")}
              >
                <X size={15} />
                Reject & Escalate
              </button>
            </div>
          </>
        ) : (
          <div style={{ fontSize: "0.88rem" }}>
            <strong>Decision recorded:</strong>{" "}
            <span style={{ textTransform: "uppercase", fontWeight: 700 }}>{status}</span>
            {operatorNotes ? ` — "${operatorNotes}"` : ""}
          </div>
        )}

        {langsmithUrl && (
          <div style={{ marginTop: 8, fontSize: "0.78rem" }}>
            <a href={langsmithUrl} target="_blank" rel="noreferrer" style={{ color: "var(--accent)" }}>
              Open LangSmith Trace Project →
            </a>
          </div>
        )}
      </div>
    </section>
  );
}
