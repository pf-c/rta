---
runbook_id: RB-016
title: Outbound Webhook Worker Queue Saturation
service_tags: webhook-relay, notification-dispatcher
severity_tags: P2, P3
---
## §1 Detection & Symptoms
`webhook-relay` queue depth exceeds 100,000 pending jobs and oldest job age >15 minutes. Worker threads are blocked retrying slow or 5xx customer endpoints without exponential backoff or per-tenant concurrency caps.

## §2 Triage Queries & Diagnostics
Inspect queue depth by tenant/destination domain and worker thread saturation:
```bash
kubectl logs -n prod deploy/webhook-relay --tail=200 | grep -E "timeout|502|503|retry"
redis-cli LLEN queue:webhooks:pending
```
Identify noisy-neighbor customer endpoints holding worker slots until the 30s HTTP timeout expires.

## §3 Remediation Steps
1. **Quarantine failing/slow tenant endpoints** into the `webhooks:slow-lane` queue (`WEBHOOK_PER_TENANT_MAX_INFLIGHT=5`) so one slow customer does not starve healthy tenants.
2. **Reduce outbound HTTP client timeout** from 30s to 8s (`WEBHOOK_HTTP_TIMEOUT_MS=8000`) and enforce jittered exponential backoff.
3. **Scale `webhook-relay` worker replicas** horizontally (`kubectl scale deploy/webhook-relay --replicas=10 -n prod`).

## §4 Rollback & Escalation
Never drop queued webhook events without tenant notification. Escalate to `#integrations-oncall` if queue growth is driven by an internal event-storm bug in `checkout-api`.
