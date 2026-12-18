---
runbook_id: RB-014
title: Downstream Timeout & Circuit Breaker Open
service_tags: checkout-api, api-gateway, notification-dispatcher
severity_tags: P1, P2
---
## §1 Detection & Symptoms
`checkout-api` logs `CircuitBreakerOpenError: upstream payment-processor exceeded 50% error threshold` and fast-fails requests with HTTP 503. Upstream P95 latency exceeds configured HTTP client timeout (e.g., 2500ms).

## §2 Triage Queries & Diagnostics
Inspect circuit breaker state metrics, upstream latency histograms, and connection pool saturation:
```bash
kubectl logs -n prod deploy/checkout-api --tail=150 | grep -E "CircuitBreaker|ReadTimeout|ConnectTimeout"
```
Verify whether downstream degradation is caused by an external provider outage, DNS timeout (see RB-009), or a recent `checkout-api` deployment that lowered timeouts aggressively.

## §3 Remediation Steps
1. **Verify if timeout config changed in recent deploy**: Roll back if a deploy reduced client timeouts below downstream P99 (`kubectl rollout undo deployment/checkout-api -n prod`).
2. **Enable graceful degradation / async queue fallback**: Toggle `CHECKOUT_ASYNC_CAPTURE_FALLBACK=true` so non-blocking notifications or secondary verifications defer to `billing-worker` queue.
3. **Avoid manual circuit breaker force-close** while downstream error rate >30%, as retrying floods the recovering dependency.

## §4 Rollback & Escalation
Monitor half-open probe success rate; once downstream returns HTTP 200 <500ms for 3 minutes, the breaker auto-closes. Escalate to `#payments-oncall` if external PSP status page confirms an outage.
