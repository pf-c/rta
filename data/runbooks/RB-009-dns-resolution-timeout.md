---
runbook_id: RB-009
title: CoreDNS Lookup Timeouts & Egress Resolution Latency
service_tags: api-gateway, webhook-relay, checkout-api
severity_tags: P1, P2
---
## §1 Detection & Symptoms
Services fail intermittent outbound calls with `socket.gaierror: Temporary failure in name resolution`, `i/o timeout` on UDP port 53, or `ndots:5` search path amplification causing 5-second DNS tail latency spikes.

## §2 Triage Queries & Diagnostics
Check CoreDNS pod CPU/memory, error metrics, and conntrack table utilization:
```bash
kubectl top pods -n kube-system -l k8s-app=kube-dns
kubectl logs -n kube-system -l k8s-app=kube-dns --tail=150 | grep -E "ERROR|SERVFAIL|timeout"
```
Verify node `nf_conntrack_count` vs `nf_conntrack_max` for UDP conntrack table drops.

## §3 Remediation Steps
1. **Scale CoreDNS replicas or enable NodeLocal DNSCache** if CoreDNS CPU exceeds 75% (`kubectl scale deploy/coredns -n kube-system --replicas=6`).
2. **Tune `ndots:2` and trailing dots** on high-QPS external hostnames (e.g., `webhook-relay` calling third-party domains) in pod `dnsConfig` to eliminate 4x redundant cluster search lookups.
3. **Inspect upstream VPC DNS resolver limits** (e.g., AWS 1024 packets/sec per ENI) and spread pods across nodes if one node hits PPS throttling.

## §4 Rollback & Escalation
Revert `dnsConfig` changes if internal short-name service discovery (`orders-db-proxy`) breaks due to missing cluster suffix. Escalate to `#sre-platform-networking` if kernel conntrack drops persist.
