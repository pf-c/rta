---
runbook_id: RB-011
title: Edge Rate Limiter False-Positive 429 Surge
service_tags: api-gateway, auth-service, checkout-api
severity_tags: P1, P2
---
## §1 Detection & Symptoms
Legitimate customers receive HTTP `429 Too Many Requests` with `Retry-After` headers across `api-gateway`. Prometheus `http_requests_total{status="429"}` spikes >5x baseline without an actual DDoS traffic increase.

## §2 Triage Queries & Diagnostics
Inspect top rate-limited client keys in Redis / Envoy rate limit service and verify `X-Forwarded-For` header parsing:
```bash
kubectl logs -n prod deploy/api-gateway --tail=150 | grep "429" | head -n 30
redis-cli --scan --pattern "ratelimit:*" | head -n 20
```
Common root cause: CDN/ALB proxy IP is hashed as the client key instead of true client IP (`numTrustedHops` misconfigured after an `api-gateway` deployment).

## §3 Remediation Steps
1. **Roll back recent edge config or gateway release** if 429 spike started right after a deploy (`kubectl rollout undo deployment/api-gateway -n prod`).
2. **Fix trusted proxy hop count** (`xff_num_trusted_hops: 2`) so Envoy extracts the real client IP rather than bucket-throttling the shared NAT/CDN IP.
3. **Temporarily raise burst quota** in `ratelimit-config` ConfigMap (`requests_per_unit: 600 -> 2000`) while verifying legitimate partner traffic.

## §4 Rollback & Escalation
Do not disable global rate limiting on `/v1/auth/login` (credential stuffing risk). Escalate to `#sre-edge-oncall` if traffic exhibits genuine botnet signatures.
