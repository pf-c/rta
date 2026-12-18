---
runbook_id: RB-015
title: PostgreSQL Row Lock Contention & Migration Deadlocks
service_tags: orders-db-proxy, checkout-api, billing-worker
severity_tags: P1, P2
---
## §1 Detection & Symptoms
Transactions fail with `psycopg.errors.DeadlockDetected` or hang indefinitely waiting on `Lock:relation` / `Lock:tuple`. Often triggered by an unguarded `ALTER TABLE` schema migration waiting for an `ACCESS EXCLUSIVE` lock behind a long-running `SELECT`.

## §2 Triage Queries & Diagnostics
Inspect blocking lock tree in PostgreSQL:
```sql
SELECT blocked.pid AS blocked_pid,
       blocking.pid AS blocking_pid,
       blocked.wait_event,
       left(blocked.query, 100) AS blocked_query,
       left(blocking.query, 100) AS blocking_query
FROM pg_stat_activity blocked
JOIN pg_stat_activity blocking ON blocking.pid = ANY(pg_blocking_pids(blocked.pid));
```

## §3 Remediation Steps
1. **Cancel the queued DDL migration first** (`SELECT pg_cancel_backend(<migration_pid>);`) if an `ALTER TABLE` is queuing all subsequent `SELECT`/`INSERT` queries behind `ACCESS EXCLUSIVE` lock.
2. **Terminate the root blocking idle-in-transaction PID** (`SELECT pg_terminate_backend(<blocking_pid>);`) if a stale worker holds a row lock.
3. **Re-run schema migrations with `SET lock_timeout = '2000ms';`** and retry logic so migrations never stall production traffic.

## §4 Rollback & Escalation
If application-level deadlocks persist between `checkout-api` and `billing-worker`, verify consistent lock ordering on `orders` rows (`ORDER BY order_id`) and escalate to `#sre-database-oncall`.
