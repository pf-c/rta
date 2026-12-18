---
runbook_id: RB-017
title: CDN Origin 504 Gateway Timeout
service_tags: api-gateway, search-indexer, checkout-api
severity_tags: P1, P2
---
## §1 Detection & Symptoms
CDN edge POPs return HTTP `504 Gateway Timeout` to clients while origin `api-gateway` logs show slow upstream processing (>30s) or dropped TCP SYN packets between CDN edge and origin Load Balancer.

## §2 Triage Queries & Diagnostics
Compare edge 504 timestamps against origin `api-gateway` request durations and LB target health:
```bash
kubectl logs -n prod deploy/api-gateway --tail=150 | awk '$NF > 10000'
```
Check if a search query change (`search-indexer`) or DB slowdown (`orders-db-proxy`) pushed origin response time past the CDN origin-read timeout (30s).

## §3 Remediation Steps
1. **Isolate slow origin route**: Identify which path (`/v1/search`, `/v1/orders/export`) exceeds 30s and apply route-level timeout or caching headers (`Cache-Control: stale-while-revalidate=60`).
2. **Check origin security group / firewall rules** if CDN POP IP ranges were updated and origin LB is dropping SYN packets.
3. **Roll back recent heavy query release** on `search-indexer` or `checkout-api` if P99 jumped right after deployment.

## §4 Rollback & Escalation
Do not raise CDN origin timeout above 60s as a permanent fix—it ties up edge connections. Escalate to `#sre-edge-oncall` if packet loss is observed at the cloud load balancer.
