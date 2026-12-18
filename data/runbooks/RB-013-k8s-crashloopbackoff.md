---
runbook_id: RB-013
title: Kubernetes CrashLoopBackOff After Release or Config Change
service_tags: checkout-api, notification-dispatcher, webhook-relay, billing-worker
severity_tags: P1, P2
---
## §1 Detection & Symptoms
`KubePodCrashLooping` alert fires for pods cycling with `CrashLoopBackOff` and exit codes `1`, `2`, or `127`. ReplicaSet availability drops below desired count immediately following a deployment or ConfigMap/Secret update.

## §2 Triage Queries & Diagnostics
Inspect previous container termination logs and Kubernetes events:
```bash
kubectl get pods -n prod -l app=<service>
kubectl logs -n prod deploy/<service> --previous --tail=100
kubectl describe deploy/<service> -n prod | tail -n 30
```
Correlate against `deployments` table for the latest `version`, `commit_sha`, and `change_summary`. Typical causes: missing required env var, failed startup DB migration, or invalid YAML/JSON config.

## §3 Remediation Steps
1. **Roll back the failing deployment** immediately if a deploy occurred in the last 30 minutes: `kubectl rollout undo deployment/<service> -n prod`.
2. **Verify required ConfigMap/Secret keys** match the release manifest (`kubectl diff` or `helm get values`).
3. **Check startup liveness/startupProbe thresholds** if the service is healthy but simply timing out during cold-start cache warming.

## §4 Rollback & Escalation
If rollback pods also CrashLoopBackOff, check shared dependencies (`orders-db-proxy`, `session-cache`) and escalate to the owning engineering team channel.
