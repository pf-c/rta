---
runbook_id: RB-002
title: PgBouncer & Database Connection Pool Exhaustion
service_tags: orders-db-proxy, checkout-api, billing-worker
severity_tags: P1, P2
---
## §1 Detection & Symptoms
Application pods log `FATAL: remaining connection slots are reserved`, `QueuePool limit of size X overflow Y reached`, or `pgbouncer: query_wait_timeout`. `cl_waiting` > 0 in PgBouncer `SHOW POOLS;` while `max_connections` on PostgreSQL approaches 100%.

## §2 Triage Queries & Diagnostics
Check PgBouncer pool saturation and idle-in-transaction sessions:
```bash
psql "$PGBOUNCER_ADMIN_URL" -c "SHOW POOLS;" -c "SHOW CLIENTS;"
```
Check PostgreSQL for leaked `idle in transaction` connections:
```sql
SELECT pid, application_name, now() - state_change AS idle_for, left(query, 120)
FROM pg_stat_activity
WHERE state = 'idle in transaction'
ORDER BY idle_for DESC LIMIT 20;
```

## §3 Remediation Steps
1. **Terminate stale `idle in transaction` backends** older than 60 seconds (`SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE state = 'idle in transaction' AND now() - state_change > interval '60 seconds';`).
2. **Verify pool mode and limits**: Ensure `orders-db-proxy` PgBouncer `pool_mode = transaction` and `default_pool_size` matches `(max_connections * 0.75) / num_pools`.
3. **Roll back recent pool size bump or worker concurrency surge** if a deployment increased `SQLALCHEMY_POOL_SIZE` or `MAX_CONCURRENCY` beyond PgBouncer capacity.

## §4 Rollback & Escalation
If `cl_waiting` persists after draining leaked transactions, temporarily pause non-critical `billing-worker` replicas (`kubectl scale deploy/billing-worker --replicas=1 -n prod`) and page `#sre-database-oncall`.
