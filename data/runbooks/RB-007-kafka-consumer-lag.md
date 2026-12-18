---
runbook_id: RB-007
title: Kafka Consumer Group Lag & Partition Rebalance Storm
service_tags: analytics-ingest, billing-worker, webhook-relay
severity_tags: P2, P3
---
## §1 Detection & Symptoms
Kafka consumer group lag exceeds SLO threshold (>50,000 messages or >10 minutes behind head). Logs show repeated `Revoking previously assigned partitions`, `MemberIdRequired`, or `CommitFailedException: commit cannot be completed since the group has already rebalanced`.

## §2 Triage Queries & Diagnostics
Inspect consumer group lag, partition assignment, and active members:
```bash
kafka-consumer-groups.sh --bootstrap-server "$KAFKA_BROKERS" --describe --group analytics-ingest-cg
kubectl logs -n prod deploy/analytics-ingest --tail=200 | grep -E "rebalance|CommitFailed|lag"
```
Verify whether downstream DB/HTTP sink latency caused `max.poll.interval.ms` (default 5m) to be exceeded, triggering continuous rebalance storms.

## §3 Remediation Steps
1. **Stop rebalance thrashing**: Increase `max.poll.interval.ms` (e.g., to `600000`) and reduce `max.poll.records` (e.g., from `500` to `100`) so each batch finishes well within the poll window.
2. **Scale consumer replicas up to partition count**: Ensure `replicas <= topic_partition_count` (`kubectl scale deploy/analytics-ingest --replicas=12 -n prod`); extra pods sit idle.
3. **Route poison-pill messages to DLQ** if a single offset fails deserialization repeatedly and blocks an entire partition.

## §4 Rollback & Escalation
Never reset consumer offsets (`--to-latest`) without explicit product owner sign-off, as it drops uningested events. Escalate to `#data-platform-oncall` if broker UnderReplicatedPartitions > 0.
