from __future__ import annotations

import hashlib
import math
import re
from typing import Literal

from langchain_google_genai import GoogleGenerativeAIEmbeddings
from pydantic import SecretStr

from app.cache.redis_cache import RedisCache
from app.config import Settings

_TOKEN_RE = re.compile(r"[a-z0-9_]+")

# Lightweight SRE domain synonyms so offline mock vectors capture semantic links
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "502": ("gateway", "upstream", "envoy", "bad_gateway", "reset"),
    "504": ("cdn", "origin", "timeout", "gateway_timeout"),
    "401": ("auth", "jwt", "jwks", "unauthorized", "signature", "kid"),
    "403": ("auth", "forbidden", "jwt", "jwks"),
    "429": ("rate", "limiter", "throttle", "quota", "xff"),
    "cpu": ("runaway", "query", "pg_stat_activity", "seq_scan", "saturation"),
    "oom": ("oomkilled", "137", "memory", "rss", "leak", "heap"),
    "oomkilled": ("oom", "137", "memory", "rss", "leak"),
    "137": ("oom", "oomkilled", "memory", "rss"),
    "pool": ("pgbouncer", "connections", "queuepool", "cl_waiting", "slots"),
    "pgbouncer": ("pool", "connections", "transaction", "slots"),
    "redis": ("evicted_keys", "maxmemory", "stampede", "cache", "allkeys"),
    "kafka": ("consumer", "lag", "rebalance", "partition", "offset"),
    "tls": ("certificate", "x509", "expired", "cert_manager", "ssl"),
    "ssl": ("tls", "certificate", "x509", "expired"),
    "dns": ("coredns", "ndots", "resolution", "gaierror", "conntrack"),
    "wal": ("disk", "replication_slot", "checkpoint", "pg_wal", "bloat"),
    "replica": ("replication", "lag", "replay_lag", "standby"),
    "crashloop": ("crashloopbackoff", "exit", "rollout", "configmap"),
    "crashloopbackoff": ("crashloop", "exit", "rollout", "configmap"),
    "circuit": ("breaker", "timeout", "503", "fallback", "upstream"),
    "deadlock": ("lock", "blocking", "pg_blocking_pids", "alter_table"),
    "lock": ("deadlock", "blocking", "access_exclusive", "contention"),
    "webhook": ("queue", "backlog", "retry", "slow_lane", "tenant"),
    "password": ("secret", "rotation", "userlist", "authentication", "pg_shadow"),
    "rotation": ("secret", "password", "auth", "externalsecret"),
}


def deterministic_embed(text: str, dim: int = 768) -> list[float]:
    """Deterministic feature-hashed unit vector for offline/mock RAG."""
    vec = [0.0] * dim
    tokens = _TOKEN_RE.findall(text.lower())
    expanded: list[str] = []
    for tok in tokens:
        expanded.append(tok)
        if tok in _SYNONYMS:
            expanded.extend(_SYNONYMS[tok])

    # Unigrams + bigrams + char 4-grams
    features: list[tuple[str, float]] = [(t, 1.0) for t in expanded]
    for i in range(len(tokens) - 1):
        features.append((f"{tokens[i]}_{tokens[i + 1]}", 1.4))
    for tok in tokens:
        if len(tok) >= 4:
            for j in range(len(tok) - 3):
                features.append((f"c4:{tok[j:j + 4]}", 0.35))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        h = int.from_bytes(digest, "little")
        idx = h % dim
        sign = 1.0 if ((h >> 63) & 1) == 0 else -1.0
        vec[idx] += sign * weight

    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


class EmbeddingService:
    """Computes embeddings via Gemini or deterministic mock with Redis caching."""

    def __init__(
        self,
        settings: Settings,
        cache: RedisCache | None = None,
        force_mode: Literal["gemini", "mock"] | None = None,
    ) -> None:
        self._settings = settings
        self._cache = cache
        self._mode: Literal["gemini", "mock"] = (
            force_mode if force_mode is not None else settings.effective_llm_mode
        )
        self._dim = settings.embedding_dim
        self._client: GoogleGenerativeAIEmbeddings | None = None
        if self._mode == "gemini":
            self._client = GoogleGenerativeAIEmbeddings(
                model=settings.gemini_embedding_model,
                api_key=SecretStr(settings.gemini_api_key),
                output_dimensionality=settings.embedding_dim,
            )

    @property
    def mode(self) -> Literal["gemini", "mock"]:
        return self._mode

    async def embed_text(
        self, text: str, *, use_cache: bool = True
    ) -> tuple[list[float], bool]:
        """Return (vector, cache_hit)."""
        if use_cache and self._cache is not None:
            cached = await self._cache.get_embedding(text)
            if cached is not None and len(cached) == self._dim:
                return cached, True

        if self._client is not None:
            vec = await self._client.aembed_query(
                text, output_dimensionality=self._dim
            )
        else:
            vec = deterministic_embed(text, dim=self._dim)

        if use_cache and self._cache is not None:
            await self._cache.set_embedding(text, vec)
        return vec, False

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self._client is not None:
            return await self._client.aembed_documents(
                texts, output_dimensionality=self._dim
            )
        return [deterministic_embed(t, dim=self._dim) for t in texts]
