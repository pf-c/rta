from pathlib import Path

from app.cache.redis_cache import hash_text, normalize_alert_text
from app.rag.chunker import load_all_runbooks
from app.rag.embeddings import deterministic_embed


def test_load_all_18_runbooks():
    runbooks_dir = Path(__file__).resolve().parents[2] / "data" / "runbooks"
    docs = load_all_runbooks(runbooks_dir)
    assert len(docs) == 18
    for doc in docs:
        assert doc.runbook_id.startswith("RB-")
        assert len(doc.chunks) >= 3
        assert any("Remediation" in c.section for c in doc.chunks)


def test_deterministic_embed_unit_norm_and_semantic_affinity():
    v_alert = deterministic_embed("PostgreSQL primary CPU 95% runaway query pg_stat_activity")
    v_db_rb = deterministic_embed("PostgreSQL High CPU & Runaway Queries pg_stat_activity terminate")
    v_tls_rb = deterministic_embed("Ingress TLS Certificate Expiration x509 cert-manager renew")

    assert len(v_alert) == 768
    norm = sum(x * x for x in v_alert) ** 0.5
    assert abs(norm - 1.0) < 1e-5

    sim_db = sum(a * b for a, b in zip(v_alert, v_db_rb))
    sim_tls = sum(a * b for a, b in zip(v_alert, v_tls_rb))
    assert sim_db > sim_tls


def test_alert_normalization_strips_volatile_timestamps_and_uuids():
    a1 = "2026-12-18T10:15:02Z ALERT 502 spike on api-gateway trace=123e4567-e89b-12d3-a456-426614174000"
    a2 = "2026-12-18T10:18:45Z  ALERT 502 spike on api-gateway trace=999e4567-e89b-12d3-a456-426614174999"
    n1 = normalize_alert_text(a1, "api-gateway")
    n2 = normalize_alert_text(a2, "api-gateway")
    assert n1 == n2
    assert hash_text(n1) == hash_text(n2)
