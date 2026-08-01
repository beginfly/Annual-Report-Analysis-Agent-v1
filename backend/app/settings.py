from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    project_root: Path
    database_url: str
    deepseek_api_key: str | None
    deepseek_base_url: str
    deepseek_model: str
    cors_origins: tuple[str, ...]
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    reranker_model: str = "BAAI/bge-reranker-base"
    rerank_candidate_k: int = 24
    search_index_dir: Path | None = None
    embedding_cache_dir: Path | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        project_root = Path(__file__).resolve().parents[2]
        origins = tuple(
            origin.strip()
            for origin in os.getenv(
                "CORS_ORIGINS",
                "http://localhost:5173,http://127.0.0.1:5173",
            ).split(",")
            if origin.strip()
        )
        return cls(
            project_root=project_root,
            database_url=os.getenv(
                "DATABASE_URL",
                "postgresql://postgres@127.0.0.1:5432/annual_reports",
            ),
            deepseek_api_key=os.getenv("DEEPSEEK_API_KEY") or None,
            deepseek_base_url=os.getenv(
                "DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"
            ).rstrip("/"),
            deepseek_model=os.getenv("DEEPSEEK_MODEL", "deepseek-v4-pro"),
            cors_origins=origins,
            embedding_model=os.getenv(
                "EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5"
            ),
            reranker_model=os.getenv(
                "RERANKER_MODEL", "BAAI/bge-reranker-base"
            ),
            rerank_candidate_k=max(
                10,
                int(os.getenv("RERANK_CANDIDATE_K", "24")),
            ),
            search_index_dir=_project_path(
                project_root,
                os.getenv("SEARCH_INDEX_DIR", "data/search_index"),
            ),
            embedding_cache_dir=_project_path(
                project_root,
                os.getenv("EMBEDDING_CACHE_DIR", ".cache/fastembed"),
            ),
        )


def _project_path(project_root: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else project_root / path
