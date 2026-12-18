---
runbook_id: RB-004
title: Auth Service 401/403 & JWKS JWT Verification Failure
service_tags: auth-service, api-gateway, checkout-api
severity_tags: P1, P2
---
## §1 Detection & Symptoms
Sudden surge in HTTP 401 Unauthorized or 403 Forbidden responses across authenticated endpoints. `auth-service` and `api-gateway` logs report `InvalidSignatureError: key id (kid) not found in JWKS`, `jwt expired`, or `clock skew exceeded`.

## §2 Triage Queries & Diagnostics
Fetch live JWKS endpoint and compare `kid` headers against failing tokens:
```bash
curl -sS https://auth.internal.prod/.well-known/jwks.json | jq '.keys[].kid'
kubectl logs -n prod deploy/auth-service --tail=150 | grep -E "JWKS|kid|401|signature"
```
Check recent `deployments` on `auth-service` for signing key rotation, `JWT_ISSUER` config changes, or Redis JWKS cache TTL changes.

## §3 Remediation Steps
1. **Restore dual-key JWKS publishing**: Ensure both the previous active public key and the new `kid` remain published in `/.well-known/jwks.json` for at least 2x max token TTL (e.g., 2 hours).
2. **Invalidate stale gateway JWKS cache** in Redis (`redis-cli DEL jwks:auth-service:v1`) or trigger `POST /internal/jwks/refresh` on `api-gateway` pods.
3. **Roll back breaking auth config release** (`kubectl rollout undo deployment/auth-service -n prod`) if `JWT_AUDIENCE` or `JWT_ISSUER` was altered.

## §4 Rollback & Escalation
Never disable JWT signature verification in production. Escalate immediately to `#security-iam-oncall` if unauthorized token minting or unexpected `kid` values appear.
