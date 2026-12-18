---
runbook_id: RB-001
title: PostgreSQL High CPU & Runaway Queries
service_tags: orders-db-proxy, checkout-api, billing-worker
severity_tags: P1, P2
---
## §1 Detection & Symptoms
Primary PostgreSQL CPU utilization exceeds 85% sustained for 5+ minutes, accompanied by elevated active backend count, increased `pg_stat_activity` active query durations (>5s), and p99 API latency spikes on `checkout-api` or `orders-db-proxy`.

## §2 Triage Queries & Diagnostics
Inspect longest-running queries and sequential scans in PostgreSQL:
```sql
SELECT pid, now() - query_start AS duration, state, wait_event_type, left(query, 180)
FROM pg_stat_activity
WHERE state = 'active' AND pid <> pg_backend_pid()
ORDER BY duration DESC LIMIT 15;
```
Correlate any recent deployment on `orders-db-proxy` or `checkout-api` that introduced an unindexed `WHERE` or `ORDER BY` clause. Check `pg_stat_statements` for top `total_exec_time` offenders.

## §3 Remediation Steps
1. **Identify and terminate runaway read queries** exceeding 30s (`SELECT pg_terminate_backend(<pid>);`) after confirming they are not schema migrations or vacuum workers.
2. **Apply emergency query timeout guardrail** for the offending application role: `ALTER ROLE app_readonly SET statement_timeout = '5000ms';`
3. **Create missing index concurrently** if a single query pattern dominates CPU: `CREATE INDEX CONCURRENTLY idx_orders_customer_created ON orders (customer_id, created_at DESC);`
4. **Scale read traffic or roll back recent bad release** via `kubectl rollout undo deployment/checkout-api -n prod` if a newly deployed release caused an N+1 or full-table scan.

## §4 Rollback & Escalation
If CPU remains above 85% for 10 minutes after terminating runaway queries, revert the `statement_timeout` override only if batch jobs fail, and escalate to `#sre-database-oncall`.
