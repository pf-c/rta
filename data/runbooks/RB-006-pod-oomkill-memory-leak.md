---
runbook_id: RB-006
title: Kubernetes Container OOMKilled (Exit Code 137)
service_tags: search-indexer, billing-worker, checkout-api
severity_tags: P1, P2
---
## §1 Detection & Symptoms
Alert fires for `KubePodOOMKilled` or `container_last_seen` restarts with `Reason: OOMKilled` and exit code `137`. Pod RSS memory climbs monotonically until hitting `resources.limits.memory`.

## §2 Triage Queries & Diagnostics
Inspect pod termination reason, memory limit, and recent RSS slope:
```bash
kubectl describe pod -n prod -l app=search-indexer | grep -A8 "Last State"
kubectl top pods -n prod -l app=search-indexer --sort-by=memory
```
Check recent `deployments` for batch size increases, unbounded in-memory caching, or Python/JVM heap tuning changes.

## §3 Remediation Steps
1. **Check for recent deploy regression**: If OOMKilled started after a release, roll back immediately (`kubectl rollout undo deployment/search-indexer -n prod`).
2. **Apply temporary memory limit & concurrency relief**: Increase `resources.limits.memory` by 50% and reduce worker batch/page size env var (`INDEX_BATCH_SIZE=250`) to stabilize processing.
3. **Capture heap profile on a canary pod** before restarting (`py-spy` / `memray` or `/debug/pprof/heap`) to isolate leaking allocations.

## §4 Rollback & Escalation
Do not set unlimited memory limits (`limits.memory` omitted), which risks node-level OOM eviction of co-located critical pods. Escalate to the owning service team if RSS continues growing linearly after rollback.
