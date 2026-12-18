from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_runbooks_dir() -> str:
    candidate = Path(__file__).resolve().parents[3] / "data" / "runbooks"
    return str(candidate)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql://rta:rta_password@localhost:5432/rta"
    redis_url: str = "redis://localhost:6379/0"

    llm_mode: Literal["auto", "gemini", "mock"] = "auto"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = 768

    langchain_tracing_v2: bool = False
    langchain_api_key: str = ""
    langsmith_api_key: str = ""
    langchain_project: str = "rta-triage-copilot"

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    runbooks_dir: str = _default_runbooks_dir()
    auto_seed_on_startup: bool = True

    @property
    def effective_llm_mode(self) -> Literal["gemini", "mock"]:
        if self.llm_mode == "gemini":
            if not self.gemini_api_key:
                return "mock"
            return "gemini"
        if self.llm_mode == "mock":
            return "mock"
        return "gemini" if bool(self.gemini_api_key.strip()) else "mock"

    @property
    def effective_langsmith_key(self) -> str:
        return self.langsmith_api_key or self.langchain_api_key

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def configure_langsmith_env(self) -> bool:
        """Propagate LangSmith settings into process env for LangChain/LangGraph."""
        key = self.effective_langsmith_key.strip()
        if key:
            os.environ["LANGCHAIN_TRACING_V2"] = "true"
            os.environ["LANGCHAIN_API_KEY"] = key
            os.environ["LANGSMITH_API_KEY"] = key
            os.environ["LANGCHAIN_PROJECT"] = self.langchain_project
            return True
        if not self.langchain_tracing_v2:
            os.environ["LANGCHAIN_TRACING_V2"] = "false"
        return False


@lru_cache
def get_settings() -> Settings:
    return Settings()
