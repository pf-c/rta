from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, cast

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.api.routes import router
from app.cache.redis_cache import RedisCache
from app.config import get_settings
from app.db.pool import create_db_pool, ensure_pgvector_extension
from app.db.seed import ensure_schema_and_seed


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    settings = get_settings()
    settings.configure_langsmith_env()

    await ensure_pgvector_extension(settings.database_url)
    pool = create_db_pool(settings.database_url)
    await pool.open()

    cache = RedisCache(settings.redis_url)
    await cache.connect()

    if settings.auto_seed_on_startup:
        await ensure_schema_and_seed(pool, settings)

    checkpointer = AsyncPostgresSaver(conn=pool)
    await checkpointer.setup()

    fastapi_app.state.settings = settings
    fastapi_app.state.pool = pool
    fastapi_app.state.cache = cache
    fastapi_app.state.checkpointer = checkpointer

    try:
        yield
    finally:
        await cache.close()
        await pool.close()


def create_app() -> FastAPI:
    settings = get_settings()
    fastapi_app = FastAPI(
        title="Autonomous Incident & Runbook Triage Agent",
        version="0.1.0",
        description="FDE-style ops copilot with pgvector hybrid RAG, Redis caching, LangGraph HITL, and SSE streaming.",
        lifespan=lifespan,
    )
    fastapi_app.add_middleware(
        cast(Any, CORSMiddleware),
        allow_origins=settings.cors_origin_list or ["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    fastapi_app.include_router(router)
    return fastapi_app


app = create_app()
