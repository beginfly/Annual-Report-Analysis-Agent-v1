"""Real PostgreSQL acceptance check for hybrid annual-report retrieval."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.data import PostgresAnnualReportData


QUERIES = (
    ("营业收入下降原因", [2024, 2025]),
    ("会计政策改变影响", [2024]),
    ("海外产能扩张", []),
)


def main() -> None:
    dsn = os.getenv(
        "DATABASE_URL",
        "postgresql://postgres@127.0.0.1:5432/annual_reports",
    )
    data = PostgresAnnualReportData(dsn, PROJECT_ROOT)
    checks = []
    for query, years in QUERIES:
        started = time.perf_counter()
        results = data.search(query=query, years=years, limit=8)
        elapsed_ms = round((time.perf_counter() - started) * 1_000, 1)
        if not results:
            raise AssertionError(f"No hybrid results for {query!r}")
        if len(results) < 5 or len(results) > 10:
            raise AssertionError(
                f"Hybrid final result count is outside 5..10: {len(results)}"
            )
        if len({row["chunk_id"] for row in results}) != len(results):
            raise AssertionError(f"Duplicate chunks returned for {query!r}")
        if not any("vector" in row["retrieval_channels"] for row in results):
            raise AssertionError(f"Dense vector recall did not participate: {query!r}")
        if not all(row["reranker_applied"] for row in results):
            raise AssertionError(f"Cross-encoder rerank was not applied: {query!r}")
        checks.append(
            {
                "query": query,
                "elapsed_ms": elapsed_ms,
                "count": len(results),
                "first": {
                    "report_year": results[0]["report_year"],
                    "page_number": results[0]["page_number"],
                    "channels": results[0]["retrieval_channels"],
                    "fusion_rank": results[0]["fusion_rank"],
                    "fusion_score": results[0]["fusion_score"],
                    "reranker_rank": results[0]["reranker_rank"],
                    "reranker_score": results[0]["reranker_score"],
                    "final_rank_score": results[0]["final_rank_score"],
                },
            }
        )

    retrieval = data.health()["retrieval"]
    if not retrieval["dense"]["ready"] or retrieval["last_dense_error"]:
        raise AssertionError(f"Dense index is not healthy: {retrieval}")
    if retrieval["last_reranker_error"]:
        raise AssertionError(f"Reranker is not healthy: {retrieval}")
    print(
        json.dumps(
            {
                "status": "pass",
                "strategy": retrieval["strategy"],
                "corpus_size": retrieval["corpus_size"],
                "dense": retrieval["dense"],
                "reranker": retrieval["reranker"],
                "queries": checks,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
