from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pgvector import Vector
from psycopg_pool import AsyncConnectionPool

from app.config import Settings, get_settings
from app.db.pool import create_db_pool, ensure_pgvector_extension
from app.rag.chunker import load_all_runbooks
from app.rag.embeddings import EmbeddingService

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

SERVICES_SEED = [
    {
        "service_id": "svc-checkout",
        "name": "checkout-api",
        "tier": "tier-0",
        "owner_team": "Core Commerce",
        "oncall_channel": "#oncall-checkout",
        "primary_db": "orders-postgres-primary",
        "repo_url": "https://github.com/acme-corp/checkout-api",
        "slo_target": 99.95,
        "metadata": {"language": "python", "runtime": "k8s-prod-us-east", "replicas": 12},
    },
    {
        "service_id": "svc-auth",
        "name": "auth-service",
        "tier": "tier-0",
        "owner_team": "Identity & Access",
        "oncall_channel": "#oncall-identity",
        "primary_db": "identity-postgres-primary",
        "repo_url": "https://github.com/acme-corp/auth-service",
        "slo_target": 99.99,
        "metadata": {"language": "go", "runtime": "k8s-prod-us-east", "replicas": 8},
    },
    {
        "service_id": "svc-orders-db",
        "name": "orders-db-proxy",
        "tier": "tier-0",
        "owner_team": "Database Reliability",
        "oncall_channel": "#sre-database-oncall",
        "primary_db": "orders-postgres-primary",
        "repo_url": "https://github.com/acme-corp/orders-db-proxy",
        "slo_target": 99.99,
        "metadata": {"engine": "pgbouncer+postgres16", "pool_mode": "transaction", "max_connections": 400},
    },
    {
        "service_id": "svc-gateway",
        "name": "api-gateway",
        "tier": "tier-0",
        "owner_team": "Edge Platform",
        "oncall_channel": "#sre-edge-oncall",
        "primary_db": None,
        "repo_url": "https://github.com/acme-corp/api-gateway",
        "slo_target": 99.99,
        "metadata": {"proxy": "envoy", "tls_managed_by": "cert-manager", "replicas": 16},
    },
    {
        "service_id": "svc-billing",
        "name": "billing-worker",
        "tier": "tier-1",
        "owner_team": "FinOps Engineering",
        "oncall_channel": "#oncall-billing",
        "primary_db": "orders-postgres-primary",
        "repo_url": "https://github.com/acme-corp/billing-worker",
        "slo_target": 99.90,
        "metadata": {"language": "python", "queue": "celery-redis", "replicas": 6},
    },
    {
        "service_id": "svc-search",
        "name": "search-indexer",
        "tier": "tier-1",
        "owner_team": "Discovery",
        "oncall_channel": "#oncall-search",
        "primary_db": "catalog-postgres-replica",
        "repo_url": "https://github.com/acme-corp/search-indexer",
        "slo_target": 99.50,
        "metadata": {"language": "python", "memory_limit": "2Gi", "replicas": 5},
    },
    {
        "service_id": "svc-session-cache",
        "name": "session-cache",
        "tier": "tier-0",
        "owner_team": "Core Platform",
        "oncall_channel": "#sre-cache-oncall",
        "primary_db": None,
        "repo_url": "https://github.com/acme-corp/session-cache",
        "slo_target": 99.99,
        "metadata": {"engine": "redis-7", "maxmemory": "16gb", "policy": "noeviction"},
    },
    {
        "service_id": "svc-analytics",
        "name": "analytics-ingest",
        "tier": "tier-2",
        "owner_team": "Data Platform",
        "oncall_channel": "#data-platform-oncall",
        "primary_db": "warehouse-cdc",
        "repo_url": "https://github.com/acme-corp/analytics-ingest",
        "slo_target": 99.00,
        "metadata": {"kafka_group": "analytics-ingest-cg", "partitions": 12, "replicas": 4},
    },
    {
        "service_id": "svc-webhook",
        "name": "webhook-relay",
        "tier": "tier-1",
        "owner_team": "Ecosystem Integrations",
        "oncall_channel": "#integrations-oncall",
        "primary_db": "webhooks-postgres",
        "repo_url": "https://github.com/acme-corp/webhook-relay",
        "slo_target": 99.50,
        "metadata": {"language": "node", "http_timeout_ms": 30000, "replicas": 4},
    },
    {
        "service_id": "svc-notify",
        "name": "notification-dispatcher",
        "tier": "tier-2",
        "owner_team": "Messaging",
        "oncall_channel": "#oncall-messaging",
        "primary_db": None,
        "repo_url": "https://github.com/acme-corp/notification-dispatcher",
        "slo_target": 99.50,
        "metadata": {"language": "go", "replicas": 4},
    },
]


def _build_deployments(now: datetime) -> list[dict]:
    return [
        {
            "deployment_id": "dep-1001",
            "service_id": "svc-checkout",
            "version": "v2.18.4",
            "commit_sha": "a91f3c2",
            "deployed_by": "ci-bot (pr #4812)",
            "deployed_at": now - timedelta(minutes=22),
            "status": "degraded",
            "change_summary": "Added unindexed customer_email sort to /v1/orders/history query and bumped SQLALCHEMY_POOL_SIZE from 15 to 40",
        },
        {
            "deployment_id": "dep-1002",
            "service_id": "svc-gateway",
            "version": "v4.11.0",
            "commit_sha": "7c4e90b",
            "deployed_by": "alice.chen",
            "deployed_at": now - timedelta(minutes=35),
            "status": "degraded",
            "change_summary": "Updated Envoy upstream idle_timeout to 120s and modified xff_num_trusted_hops from 2 to 1",
        },
        {
            "deployment_id": "dep-1003",
            "service_id": "svc-auth",
            "version": "v3.9.2",
            "commit_sha": "5b12d8e",
            "deployed_by": "sec-rotation-bot",
            "deployed_at": now - timedelta(minutes=45),
            "status": "succeeded",
            "change_summary": "Rotated primary RSA signing key kid=2026-12-18 and removed legacy kid=2026-11-01 from JWKS",
        },
        {
            "deployment_id": "dep-1004",
            "service_id": "svc-search",
            "version": "v1.24.1",
            "commit_sha": "e209f11",
            "deployed_by": "marcus.li",
            "deployed_at": now - timedelta(hours=2),
            "status": "succeeded",
            "change_summary": "Increased INDEX_BATCH_SIZE from 250 to 2500 and enabled full-document in-memory cache",
        },
        {
            "deployment_id": "dep-1005",
            "service_id": "svc-billing",
            "version": "v2.5.0",
            "commit_sha": "99d1a04",
            "deployed_by": "vault-sync-job",
            "deployed_at": now - timedelta(minutes=18),
            "status": "degraded",
            "change_summary": "Applied rotated db-credentials secret v14 for app_rw before orders-db-proxy userlist reload",
        },
        {
            "deployment_id": "dep-1006",
            "service_id": "svc-orders-db",
            "version": "v1.12.0",
            "commit_sha": "3f80c44",
            "deployed_by": "dba-migration-runner",
            "deployed_at": now - timedelta(minutes=50),
            "status": "succeeded",
            "change_summary": "Started online ALTER TABLE orders ADD COLUMN promo_code without lock_timeout",
        },
        {
            "deployment_id": "dep-1007",
            "service_id": "svc-analytics",
            "version": "v1.8.3",
            "commit_sha": "11a7f33",
            "deployed_by": "ci-bot (pr #4790)",
            "deployed_at": now - timedelta(hours=5),
            "status": "succeeded",
            "change_summary": "Upgraded Kafka client max.poll.records=1000 for clickstream ingestion",
        },
        {
            "deployment_id": "dep-1008",
            "service_id": "svc-webhook",
            "version": "v1.15.2",
            "commit_sha": "44c8e21",
            "deployed_by": "priya.nair",
            "deployed_at": now - timedelta(hours=8),
            "status": "succeeded",
            "change_summary": "Enabled retry backoff for 5xx tenant webhook deliveries",
        },
        {
            "deployment_id": "dep-1009",
            "service_id": "svc-notify",
            "version": "v1.4.9",
            "commit_sha": "d830a71",
            "deployed_by": "ci-bot (pr #4805)",
            "deployed_at": now - timedelta(minutes=12),
            "status": "degraded",
            "change_summary": "Removed default fallback for SMTP_RELAY_HOST env var in Helm chart",
        },
        {
            "deployment_id": "dep-1010",
            "service_id": "svc-session-cache",
            "version": "v7.2.4",
            "commit_sha": "6f21b99",
            "deployed_by": "platform-bot",
            "deployed_at": now - timedelta(days=1),
            "status": "succeeded",
            "change_summary": "Increased session TTL from 3600s to 86400s without raising maxmemory",
        },
    ]


def _build_alerts(now: datetime) -> list[dict]:
    return [
        {
            "alert_id": "ALT-9001",
            "service_id": "svc-orders-db",
            "severity": "P1",
            "title": "PostgreSQL Primary CPU > 94% for 8m",
            "raw_payload": {
                "metric": "rds_cpu_utilization",
                "value": 94.6,
                "active_queries": 68,
                "sample_query": "SELECT * FROM orders WHERE customer_email = $1 ORDER BY created_at DESC",
            },
            "status": "firing",
            "fired_at": now - timedelta(minutes=8),
        },
        {
            "alert_id": "ALT-9002",
            "service_id": "svc-gateway",
            "severity": "P1",
            "title": "HTTP 502 Bad Gateway Spike (>6.4%) on api-gateway",
            "raw_payload": {
                "route": "/v1/checkout/*",
                "error_rate_pct": 6.4,
                "envoy_flag": "UC upstream_reset_before_response_started",
            },
            "status": "firing",
            "fired_at": now - timedelta(minutes=14),
        },
        {
            "alert_id": "ALT-9003",
            "service_id": "svc-auth",
            "severity": "P1",
            "title": "401 InvalidSignatureError surge: kid=2026-11-01 not found in JWKS",
            "raw_payload": {
                "error": "InvalidSignatureError: key id (kid) not found in JWKS",
                "http_401_rate": 1420,
            },
            "status": "firing",
            "fired_at": now - timedelta(minutes=11),
        },
        {
            "alert_id": "ALT-9004",
            "service_id": "svc-search",
            "severity": "P2",
            "title": "KubePodOOMKilled Exit Code 137 on search-indexer",
            "raw_payload": {
                "pod": "search-indexer-7d98b6f4c-x2k9p",
                "exit_code": 137,
                "memory_limit": "2Gi",
            },
            "status": "firing",
            "fired_at": now - timedelta(minutes=25),
        },
        {
            "alert_id": "ALT-9005",
            "service_id": "svc-session-cache",
            "severity": "P1",
            "title": "Redis maxmemory reached — evicted_keys spike & OOM command errors",
            "raw_payload": {
                "used_memory_gb": 15.98,
                "maxmemory_gb": 16.0,
                "evicted_keys_per_sec": 420,
            },
            "status": "firing",
            "fired_at": now - timedelta(minutes=19),
        },
        {
            "alert_id": "ALT-9006",
            "service_id": "svc-analytics",
            "severity": "P2",
            "title": "Kafka consumer group analytics-ingest-cg lag > 140k messages",
            "raw_payload": {
                "consumer_group": "analytics-ingest-cg",
                "lag": 143200,
                "error": "CommitFailedException: group has already rebalanced",
            },
            "status": "firing",
            "fired_at": now - timedelta(minutes=30),
        },
    ]


async def ensure_schema_and_seed(
    pool: AsyncConnectionPool,
    settings: Settings,
    *,
    force_reseed_runbooks: bool = False,
) -> dict[str, int]:
    """Create database tables, seed relational data, and embed runbook chunks."""
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    now = datetime.now(UTC)

    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            for stmt in [s.strip() for s in schema_sql.split(";") if s.strip()]:
                await cur.execute(stmt)

            for svc in SERVICES_SEED:
                await cur.execute(
                    """
                    INSERT INTO services (service_id, name, tier, owner_team, oncall_channel, primary_db, repo_url, slo_target, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                    ON CONFLICT (service_id) DO UPDATE SET
                        name = EXCLUDED.name,
                        tier = EXCLUDED.tier,
                        owner_team = EXCLUDED.owner_team,
                        oncall_channel = EXCLUDED.oncall_channel,
                        primary_db = EXCLUDED.primary_db,
                        repo_url = EXCLUDED.repo_url,
                        slo_target = EXCLUDED.slo_target,
                        metadata = EXCLUDED.metadata;
                    """,
                    (
                        svc["service_id"],
                        svc["name"],
                        svc["tier"],
                        svc["owner_team"],
                        svc["oncall_channel"],
                        svc["primary_db"],
                        svc["repo_url"],
                        svc["slo_target"],
                        json.dumps(svc["metadata"]),
                    ),
                )

            for dep in _build_deployments(now):
                await cur.execute(
                    """
                    INSERT INTO deployments (deployment_id, service_id, version, commit_sha, deployed_by, deployed_at, status, change_summary)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (deployment_id) DO UPDATE SET
                        version = EXCLUDED.version,
                        deployed_at = EXCLUDED.deployed_at,
                        status = EXCLUDED.status,
                        change_summary = EXCLUDED.change_summary;
                    """,
                    (
                        dep["deployment_id"],
                        dep["service_id"],
                        dep["version"],
                        dep["commit_sha"],
                        dep["deployed_by"],
                        dep["deployed_at"],
                        dep["status"],
                        dep["change_summary"],
                    ),
                )

            for alt in _build_alerts(now):
                await cur.execute(
                    """
                    INSERT INTO alerts (alert_id, service_id, severity, title, raw_payload, status, fired_at)
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
                    ON CONFLICT (alert_id) DO UPDATE SET
                        title = EXCLUDED.title,
                        raw_payload = EXCLUDED.raw_payload,
                        status = EXCLUDED.status,
                        fired_at = EXCLUDED.fired_at;
                    """,
                    (
                        alt["alert_id"],
                        alt["service_id"],
                        alt["severity"],
                        alt["title"],
                        json.dumps(alt["raw_payload"]),
                        alt["status"],
                        alt["fired_at"],
                    ),
                )

            await cur.execute("SELECT COUNT(*) AS cnt FROM runbook_chunks;")
            row = await cur.fetchone()
            existing_chunks = int(row["cnt"]) if row is not None else 0

    docs = load_all_runbooks(settings.runbooks_dir)
    all_chunks = [chunk for doc in docs for chunk in doc.chunks]

    inserted_chunks = 0
    if force_reseed_runbooks or existing_chunks < len(all_chunks):
        embedder = EmbeddingService(settings=settings)
        vectors = await embedder.embed_documents([c.content for c in all_chunks])
        async with pool.connection() as conn, conn.cursor() as cur:
            for chunk, vec in zip(all_chunks, vectors, strict=True):
                await cur.execute(
                    """
                        INSERT INTO runbook_chunks (
                            chunk_id, runbook_id, title, section, service_tags,
                            severity_tags, content, source_path, chunk_index, embedding
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (chunk_id) DO UPDATE SET
                            title = EXCLUDED.title,
                            section = EXCLUDED.section,
                            service_tags = EXCLUDED.service_tags,
                            severity_tags = EXCLUDED.severity_tags,
                            content = EXCLUDED.content,
                            source_path = EXCLUDED.source_path,
                            chunk_index = EXCLUDED.chunk_index,
                            embedding = EXCLUDED.embedding;
                        """,
                    (
                        chunk.chunk_id,
                        chunk.runbook_id,
                        chunk.title,
                        chunk.section,
                        chunk.service_tags,
                        chunk.severity_tags,
                        chunk.content,
                        chunk.source_path,
                        chunk.chunk_index,
                        Vector(vec),
                    ),
                )
                inserted_chunks += 1

    return {
        "services": len(SERVICES_SEED),
        "deployments": len(_build_deployments(now)),
        "alerts": len(_build_alerts(now)),
        "runbooks": len(docs),
        "chunks_seeded": inserted_chunks or existing_chunks,
    }


async def _main() -> None:
    settings = get_settings()
    await ensure_pgvector_extension(settings.database_url)
    pool = create_db_pool(settings.database_url)
    await pool.open()
    try:
        stats = await ensure_schema_and_seed(pool, settings, force_reseed_runbooks=True)
        print(f"Seed complete: {stats}")
    finally:
        await pool.close()


if __name__ == "__main__":
    import sys

    if sys.platform == "win32":
        asyncio.run(_main(), loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(_main())
