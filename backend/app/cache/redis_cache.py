from __future__ import annotations

import hashlib
import json
import re
from typing import Any

import redis.asyncio as aioredis

_VOLATILE_PATTERNS = [
    re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE),
    re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b", re.IGNORECASE),
    re.compile(r"\b\d{2}:\d{2}:\d{2}\b"),
]


def normalize_alert_text(alert_text: str, service_hint: str | None = None) -> str:
    """Normalize alert strings so repeated alerts with varying timestamps/UUIDs hit cache."""
    cleaned = alert_text.strip().lower()
    for pat in _VOLATILE_PATTERNS:
        cleaned = pat.sub("<ts_or_id>", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    if service_hint:
        cleaned = f"{service_hint.strip().lower()}::{cleaned}"
    return cleaned


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class RedisCache:
    """Async Redis cache for embeddings and normalized triage responses."""

    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url
        self._client: aioredis.Redis | None = None

    async def connect(self) -> None:
        self._client = aioredis.from_url(
            self._redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def ping(self) -> bool:
        if self._client is None:
            return False
        try:
            return bool(await self._client.ping())
        except (aioredis.RedisError, OSError, TimeoutError):
            return False

    async def flush_eval_keys(self) -> None:
        if self._client is None:
            return
        try:
            for pattern in ("emb:v1:*", "triage:v1:*"):
                keys = [k async for k in self._client.scan_iter(match=pattern)]
                if keys:
                    await self._client.delete(*keys)
        except (aioredis.RedisError, OSError, TimeoutError):
            return

    async def get_embedding(self, text: str) -> list[float] | None:
        if self._client is None:
            return None
        key = f"emb:v1:{hash_text(text.strip().lower())}"
        try:
            raw = await self._client.get(key)
            if not raw:
                return None
            return json.loads(raw)
        except (aioredis.RedisError, json.JSONDecodeError, OSError, TimeoutError):
            return None

    async def set_embedding(self, text: str, vector: list[float], ttl: int = 86400) -> None:
        if self._client is None:
            return
        key = f"emb:v1:{hash_text(text.strip().lower())}"
        try:
            await self._client.set(key, json.dumps(vector), ex=ttl)
        except (aioredis.RedisError, OSError, TimeoutError):
            return

    async def get_triage_response(
        self, alert_text: str, service_hint: str | None = None
    ) -> dict[str, Any] | None:
        if self._client is None:
            return None
        norm = normalize_alert_text(alert_text, service_hint)
        key = f"triage:v1:{hash_text(norm)}"
        try:
            raw = await self._client.get(key)
            if not raw:
                return None
            return json.loads(raw)
        except (aioredis.RedisError, json.JSONDecodeError, OSError, TimeoutError):
            return None

    async def set_triage_response(
        self,
        alert_text: str,
        payload: dict[str, Any],
        service_hint: str | None = None,
        ttl: int = 1800,
    ) -> None:
        if self._client is None:
            return
        norm = normalize_alert_text(alert_text, service_hint)
        key = f"triage:v1:{hash_text(norm)}"
        try:
            await self._client.set(key, json.dumps(payload), ex=ttl)
        except (aioredis.RedisError, OSError, TimeoutError):
            return
