---
runbook_id: RB-012
title: PostgreSQL Read Replica Replication Lag
service_tags: orders-db-proxy, search-indexer, analytics-ingest
severity_tags: P2
---
## §1 Detection & Symptoms
Streaming replication lag on read replicas exceeds 15 seconds (`pg_stat_replication` replay lag), causing stale read-after-write results in `checkout-api` or `search-indexer`, or `canceling statement due to conflict with recovery` errors.

## §2 Triage Queries & Diagnostics
Measure byte lag and replay delay on primary and replica:
```sql
SELECT client_addr, state,
       pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS lag_bytes,
       replay_lag
FROM pg_stat_replication;
```
Check if a long analytical query on the replica is blocking WAL replay (`max_standby_streaming_delay`), or if a bulk backfill on primary is saturating replica IOPS.

## §3 Remediation Steps
1. **Cancel conflicting long-running replica queries** (`SELECT pg_terminate_backend(pid)` on the replica for queries >60s) or temporarily enable `hot_standby_feedback = off`.
2. **Route read-your-own-writes endpoints to primary** via `orders-db-proxy` feature flag (`READ_REPLICA_ROUTING=disabled`) until lag drops below 1 second.
3. **Throttle bulk backfill jobs** in `analytics-ingest` / `billing-worker` (`BATCH_SLEEP_MS=200`).

## §4 Rollback & Escalation
Re-enable read replica routing gradually (10% -> 50% -> 100%) once `replay_lag < 1s` for 5 minutes. Escalate to `#sre-database-oncall` if replica falls out of sync and requires `pg_basebackup`.
