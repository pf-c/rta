---
runbook_id: RB-008
title: Ingress TLS Certificate Expiration & Handshake Failure
service_tags: api-gateway, webhook-relay, auth-service
severity_tags: P1
---
## §1 Detection & Symptoms
External clients and synthetic probes fail with `x509: certificate has expired`, `SSL_ERROR_EXPIRED_CERT_ALERT`, or `cert-manager` alerts `CertManagerCertExpirySoon` (<48h remaining).

## §2 Triage Queries & Diagnostics
Verify the live served leaf certificate chain and cert-manager status:
```bash
echo | openssl s_client -servername api.example.com -connect api.example.com:443 2>/dev/null | openssl x509 -noout -dates -issuer -subject
kubectl get certificate,certificaterequest,order -A
```
Check `cert-manager` logs for ACME DNS-01 / HTTP-01 challenge failures or IAM permissions errors.

## §3 Remediation Steps
1. **Force certificate renewal via cert-manager**: Annotate or delete the failing `CertificateRequest` / trigger `cmctl renew -n prod api-gateway-tls`.
2. **Fix ACME solver blocker**: If HTTP-01 challenge is blocked by WAF/rate-limiting on `/.well-known/acme-challenge/`, add an explicit bypass rule or switch to DNS-01.
3. **Verify secret reload**: Confirm ingress controller (`ingress-nginx` / Envoy) picked up the updated `tls.crt` serial via `openssl s_client`.

## §4 Rollback & Escalation
Never disable TLS verification on internal or external relays as a workaround. Escalate to `#sre-security-infra` if ACME rate limits (`too many certificates already issued`) are hit.
