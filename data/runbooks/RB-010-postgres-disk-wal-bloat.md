---
runbook_id: RB-010
title: Primary DB Disk Pressure & Uncheckpointed WAL Bloat
service_tags: orders-db-proxy, billing-worker, analytics-ingest
severity_tags: P1, P2
---
## §1 Detection & Symptoms
PostgreSQL primary volume utilization crosses 85% (`disk_used_percent > 85`), or `pg_wal` directory grows rapidly due to an orphaned logical/physical replication slot or long-running `COPY`/bulk delete preventing WAL recycling.

## §2 Triage Queries & Diagnostics
Check replication slots holding back WAL segments and largest tables/WAL files:
```sql
SELECT slot_name, slot_type, active, restart_lsn,
       pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) AS retained_wal
FROM pg_replication_slots;
```
Check disk usage on `/var/lib/postgresql/data/pg_wal` and check `pg_stat_activity` for transactions open > 1 hour blocking `VACUUM`.

## §3 Remediation Steps
1. **Drop inactive/abandoned replication slots** (`SELECT pg_drop_replication_slot('stale_cdc_slot');`) only after confirming the downstream consumer (`analytics-ingest` CDC) is decommissioned or re-bootstrapped.
2. **Issue manual `CHECKPOINT;`** after resolving long-running write transactions so PostgreSQL recycles old WAL segments.
3. **Expand persistent volume (EBS/PD)** if table growth itself exceeds 80%, then run `VACUUM (VERBOSE, ANALYZE)` on bloated tables.

## §4 Rollback & Escalation
Never manually `rm` files inside `pg_wal/`, which corrupts crash recovery. Escalate immediately to `#sre-database-oncall` if free disk drops below 5%.
