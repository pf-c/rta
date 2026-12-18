---
runbook_id: RB-005
title: Redis Evictions & Cache Stampede Mitigation
service_tags: session-cache, api-gateway, checkout-api
severity_tags: P1, P2
---
## §1 Detection & Symptoms
Redis `used_memory` reaches `maxmemory`, triggering `evicted_keys` > 0/sec and `OOM command not allowed when used memory > 'maxmemory'`. Downstream `checkout-api` and `orders-db-proxy` experience simultaneous DB CPU spikes due to cache misses falling through to PostgreSQL.

## §2 Triage Queries & Diagnostics
Inspect Redis memory stats, keyspace hit ratio, and big keys:
```bash
redis-cli INFO memory | grep -E "used_memory_human|maxmemory_human|mem_fragmentation_ratio"
redis-cli INFO stats | grep -E "evicted_keys|keyspace_hits|keyspace_misses"
redis-cli --bigkeys -i 0.1
```
Check if a recent deploy removed TTLs or increased payload size stored in `session-cache`.

## §3 Remediation Steps
1. **Enable request coalescing / singleflight** or probabilistic early expiration (`XFetch`) on hot keys so only one worker recomputes an expired cache entry.
2. **Purge bloated non-critical prefixes** using `SCAN` + `UNLINK` (never `KEYS *` in prod) for keys missing TTLs (`TTL == -1`).
3. **Increase Redis memory tier or set `maxmemory-policy allkeys-lru`** if `noeviction` is causing write errors for session tokens.

## §4 Rollback & Escalation
Avoid `FLUSHALL` or `FLUSHDB`, as wiping active sessions causes an immediate thundering herd on PostgreSQL and `auth-service`. Escalate to `#sre-cache-oncall` if fragmentation ratio exceeds 2.0.
