---
runbook_id: RB-018
title: Database Credential Rotation Auth Mismatch
service_tags: orders-db-proxy, auth-service, billing-worker, checkout-api
severity_tags: P1
---
## §1 Detection & Symptoms
After a scheduled secret rotation, pods fail database connections with `FATAL: password authentication failed for user "app_rw"`. Errors cluster on newly scheduled pods or across an entire deployment that picked up rotated Secrets before PostgreSQL/PgBouncer updated—or vice versa.

## §2 Triage Queries & Diagnostics
Compare active secret version in Kubernetes / Secret Manager against PgBouncer `userlist.txt` and PostgreSQL `pg_shadow`:
```bash
kubectl get secret db-credentials -n prod -o jsonpath='{.metadata.annotations.secret-version}'
kubectl logs -n prod deploy/billing-worker --tail=80 | grep -i "password authentication failed"
```
Check `deployments` table for recent secret-sync or `orders-db-proxy` config updates.

## §3 Remediation Steps
1. **Restore dual-user / dual-password overlap**: Ensure both `app_rw_v1` and `app_rw_v2` roles (or previous password hash in PgBouncer `userlist.txt`) remain valid during the rolling restart window.
2. **Re-sync ExternalSecret / SecretStore** (`kubectl annotate externalsecret db-credentials force-sync=$(date +%s) -n prod`) and verify `orders-db-proxy` reloads config (`kill -HUP` / rolling restart).
3. **Restart failing application pods** (`kubectl rollout restart deployment/billing-worker -n prod`) only after verifying the target secret matches PostgreSQL.

## §4 Rollback & Escalation
Never paste plaintext credentials into Slack or tickets. Escalate to `#sre-security-infra` + `#sre-database-oncall` if automated rotation job is stuck mid-state.
