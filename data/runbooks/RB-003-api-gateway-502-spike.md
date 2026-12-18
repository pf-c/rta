---
runbook_id: RB-003
title: API Gateway Upstream 502 Bad Gateway Spike
service_tags: api-gateway, checkout-api, auth-service
severity_tags: P1, P2
---
## §1 Detection & Symptoms
Edge HTTP 502 error rate exceeds 2% across `api-gateway` routes. Ingress / Envoy access logs show `upstream_reset_before_response_started{connection_termination}` or `URX` / `UC` response flags immediately following a deployment or pod scaling event.

## §2 Triage Queries & Diagnostics
Inspect Envoy/Ingress upstream health and recent pod restarts:
```bash
kubectl get pods -n prod -l app.kubernetes.io/part-of=edge -o wide
kubectl logs -n prod deploy/api-gateway --tail=200 | grep " 502 "
```
Check `deployments` table for releases in the last 2 hours on `api-gateway` or downstream services (`checkout-api`, `auth-service`). Verify keepalive timeout mismatch (`upstream_keepalive_timeout` < backend idle timeout causes half-closed socket resets).

## §3 Remediation Steps
1. **Verify if a recent deploy correlates with the 502 onset**: If 502 rate jumped immediately after a deploy, execute an immediate canary/deployment rollback: `kubectl rollout undo deployment/api-gateway -n prod`.
2. **Align HTTP keepalive and graceful shutdown**: Ensure backend `timeout_keep_alive` (e.g. 65s) exceeds Envoy/ALB idle timeout (60s) and `preStop` lifecycle hook sleeps 10s before SIGTERM drains connections.
3. **Reset unhealthy upstream endpoints** by cycling only crashing pods (`kubectl delete pod <pod> -n prod`) while monitoring readiness probe `/healthz`.

## §4 Rollback & Escalation
Do not disable readiness probes during a 502 storm. If rollback does not drop 502s below 0.5% within 5 minutes, shift traffic to secondary region via DNS weighted record and escalate to `#sre-edge-oncall`.
