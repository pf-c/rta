import { Play, Sparkles } from "lucide-react";
import type { SampleAlert } from "../types/triage";

interface AlertComposerProps {
  alertText: string;
  onAlertTextChange: (value: string) => void;
  serviceHint: string;
  onServiceHintChange: (value: string) => void;
  bypassCache: boolean;
  onBypassCacheChange: (value: boolean) => void;
  isStreaming: boolean;
  sampleAlerts: SampleAlert[];
  onSubmit: () => void;
}

const KNOWN_SERVICES = [
  "",
  "orders-db-proxy",
  "api-gateway",
  "auth-service",
  "checkout-api",
  "session-cache",
  "search-indexer",
  "analytics-ingest",
  "billing-worker",
  "webhook-relay",
  "notification-dispatcher",
];

const FALLBACK_SAMPLES: Array<{ label: string; service: string; text: string }> = [
  {
    label: "High DB CPU",
    service: "orders-db-proxy",
    text: "P1 CRITICAL: orders-postgres-primary CPU > 94% for 8m; pg_stat_activity shows 68 active queries running sequential scan on orders table.",
  },
  {
    label: "502 Spike",
    service: "api-gateway",
    text: "P1: HTTP 502 Bad Gateway rate jumped to 6.4% on api-gateway route /v1/checkout/* with Envoy UC upstream_reset_before_response_started.",
  },
  {
    label: "Auth JWKS Failure",
    service: "auth-service",
    text: "P1: Surge of HTTP 401 InvalidSignatureError: key id (kid) 2026-11-01 not found in JWKS across auth-service after key rotation.",
  },
  {
    label: "Redis Evictions",
    service: "session-cache",
    text: "P1: session-cache Redis used_memory hit 16GB maxmemory; evicted_keys/sec > 420 and OOM command not allowed errors.",
  },
];

export function AlertComposer({
  alertText,
  onAlertTextChange,
  serviceHint,
  onServiceHintChange,
  bypassCache,
  onBypassCacheChange,
  isStreaming,
  sampleAlerts,
  onSubmit,
}: AlertComposerProps) {
  const chips =
    sampleAlerts.length > 0
      ? sampleAlerts.slice(0, 6).map((a) => ({
          label: `${a.severity}: ${a.service_name}`,
          service: a.service_name,
          text: `${a.severity} [${a.alert_id}] ${a.title} — payload: ${JSON.stringify(a.raw_payload)}`,
        }))
      : FALLBACK_SAMPLES;

  return (
    <section className="card">
      <div className="card-title">
        <span>Incoming Production Alert</span>
        <span className="pill info">
          <Sparkles size={12} /> LangGraph + pgvector
        </span>
      </div>

      <textarea
        className="alert-box"
        placeholder="Paste raw PagerDuty / Prometheus / Datadog alert payload here..."
        value={alertText}
        onChange={(e) => onAlertTextChange(e.target.value)}
      />

      <div className="sample-chips">
        {chips.map((chip) => (
          <button
            key={chip.label}
            type="button"
            className="chip-btn"
            onClick={() => {
              onAlertTextChange(chip.text);
              onServiceHintChange(chip.service);
            }}
          >
            {chip.label}
          </button>
        ))}
      </div>

      <label
        style={{
          display: "block",
          fontSize: "0.78rem",
          color: "var(--muted)",
          marginBottom: 6,
        }}
      >
        Service Hint (optional)
      </label>
      <select
        value={serviceHint}
        onChange={(e) => onServiceHintChange(e.target.value)}
      >
        {KNOWN_SERVICES.map((svc) => (
          <option key={svc || "auto"} value={svc}>
            {svc || "Auto-detect from alert payload"}
          </option>
        ))}
      </select>

      <div className="controls-row">
        <label className="checkbox-label">
          <input
            type="checkbox"
            checked={bypassCache}
            onChange={(e) => onBypassCacheChange(e.target.checked)}
          />
          Bypass Redis Cache
        </label>

        <button
          type="button"
          className="btn btn-primary"
          disabled={isStreaming || alertText.trim().length < 5}
          onClick={onSubmit}
        >
          <Play size={15} />
          {isStreaming ? "Triaging..." : "Run Triage"}
        </button>
      </div>
    </section>
  );
}
