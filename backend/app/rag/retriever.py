from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pgvector import Vector
from psycopg_pool import AsyncConnectionPool

from app.rag.embeddings import EmbeddingService

_WORD_RE = re.compile(r"[a-zA-Z0-9_]{2,}")


@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: str
    runbook_id: str
    title: str
    section: str
    service_tags: list[str]
    content: str
    score: float
    vector_score: float
    fts_score: float

    def to_dict(self) -> dict:
        return {
            "chunk_id": self.chunk_id,
            "runbook_id": self.runbook_id,
            "title": self.title,
            "section": self.section,
            "service_tags": self.service_tags,
            "content": self.content,
            "score": round(self.score, 5),
            "vector_score": round(self.vector_score, 4),
            "fts_score": round(self.fts_score, 4),
        }


def _or_tsquery(query: str) -> str:
    """Build an OR-joined tsquery string so noisy alert payloads still match FTS."""
    tokens = _WORD_RE.findall(query.lower())
    seen: list[str] = []
    for tok in tokens:
        if tok not in seen and len(tok) >= 2:
            seen.append(tok)
        if len(seen) >= 16:
            break
    if not seen:
        return "alert"
    return " | ".join(seen)


class HybridRunbookRetriever:
    """Hybrid pgvector + Postgres FTS retriever with Reciprocal Rank Fusion (RRF)."""

    def __init__(self, pool: AsyncConnectionPool, embedder: EmbeddingService) -> None:
        self._pool = pool
        self._embedder = embedder

    async def search(
        self,
        query: str,
        *,
        service_hint: str | None = None,
        top_k: int = 5,
        mode: Literal["hybrid", "vector_only"] = "hybrid",
        use_cache: bool = True,
    ) -> tuple[list[RetrievedChunk], bool]:
        """Return (ranked_chunks, embedding_cache_hit)."""
        query_vec, emb_cache_hit = await self._embedder.embed_text(
            query, use_cache=use_cache
        )
        vec_param = Vector(query_vec)

        async with self._pool.connection() as conn:
            if mode == "vector_only":
                sql = """
                SELECT chunk_id, runbook_id, title, section, service_tags, content,
                       (1 - (embedding <=> %s))::float AS vector_score,
                       0.0::float AS fts_score,
                       (1 - (embedding <=> %s))::float AS rrf_score
                FROM runbook_chunks
                ORDER BY embedding <=> %s ASC
                LIMIT %s;
                """
                async with conn.cursor() as cur:
                    await cur.execute(sql, (vec_param, vec_param, vec_param, top_k))
                    rows = await cur.fetchall()
            else:
                or_query = _or_tsquery(query)
                svc = (service_hint or "").strip().lower()
                sql = """
                WITH vec_ranked AS (
                    SELECT chunk_id,
                           (1 - (embedding <=> %s))::float AS vector_score,
                           ROW_NUMBER() OVER (ORDER BY embedding <=> %s ASC) AS v_rank
                    FROM runbook_chunks
                    ORDER BY embedding <=> %s ASC
                    LIMIT 30
                ),
                fts_ranked AS (
                    SELECT chunk_id,
                           ts_rank_cd(
                               search_tsv,
                               to_tsquery('english', %s)
                           )::float AS fts_score,
                           ROW_NUMBER() OVER (
                               ORDER BY ts_rank_cd(
                                   search_tsv,
                                   to_tsquery('english', %s)
                               ) DESC
                           ) AS f_rank
                    FROM runbook_chunks
                    WHERE search_tsv @@ to_tsquery('english', %s)
                    LIMIT 30
                ),
                combined AS (
                    SELECT COALESCE(v.chunk_id, f.chunk_id) AS chunk_id,
                           COALESCE(v.vector_score, 0.0) AS vector_score,
                           COALESCE(f.fts_score, 0.0) AS fts_score,
                           (
                               COALESCE(1.0 / (60.0 + v.v_rank), 0.0) +
                               COALESCE(1.0 / (60.0 + f.f_rank), 0.0)
                           ) AS base_rrf
                    FROM vec_ranked v
                    FULL OUTER JOIN fts_ranked f ON v.chunk_id = f.chunk_id
                )
                SELECT rc.chunk_id, rc.runbook_id, rc.title, rc.section,
                       rc.service_tags, rc.content,
                       c.vector_score,
                       c.fts_score,
                       (
                           c.base_rrf +
                           CASE
                               WHEN %s <> '' AND %s = ANY(rc.service_tags) THEN 0.012
                               ELSE 0.0
                           END +
                           CASE
                               WHEN rc.section LIKE '%%Remediation%%' THEN 0.004
                               ELSE 0.0
                           END
                       )::float AS rrf_score
                FROM combined c
                JOIN runbook_chunks rc ON rc.chunk_id = c.chunk_id
                ORDER BY rrf_score DESC, c.vector_score DESC
                LIMIT %s;
                """
                async with conn.cursor() as cur:
                    await cur.execute(
                        sql,
                        (
                            vec_param,
                            vec_param,
                            vec_param,
                            or_query,
                            or_query,
                            or_query,
                            svc,
                            svc,
                            top_k,
                        ),
                    )
                    rows = await cur.fetchall()

        chunks = [
            RetrievedChunk(
                chunk_id=row["chunk_id"],
                runbook_id=row["runbook_id"],
                title=row["title"],
                section=row["section"],
                service_tags=list(row["service_tags"] or []),
                content=row["content"],
                score=float(row["rrf_score"]),
                vector_score=float(row["vector_score"]),
                fts_score=float(row["fts_score"]),
            )
            for row in rows
        ]
        return chunks, emb_cache_hit
