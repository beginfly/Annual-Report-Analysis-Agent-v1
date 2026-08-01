from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator, Protocol

import psycopg
from psycopg.rows import dict_row

from annual_report_agent.chunking import build_search_chunks

from .catalog import CORE_CONCEPTS, CONCEPTS, concept_payload
from .retrieval import (
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_RERANKER_MODEL,
    HybridRetriever,
)


class AnnualReportData(Protocol):
    def health(self) -> dict[str, Any]: ...

    def overview(self) -> dict[str, Any]: ...

    def facts(
        self,
        *,
        concept_ids: list[str],
        years: list[int],
        scope: str,
        current_only: bool,
        limit: int,
    ) -> list[dict[str, Any]]: ...

    def evidence(self, fact_id: str) -> dict[str, Any] | None: ...

    def table(self, table_id: str) -> dict[str, Any] | None: ...

    def search(
        self, *, query: str, years: list[int], limit: int
    ) -> list[dict[str, Any]]: ...

    def document_path(self, document_id: str) -> Path | None: ...


class PostgresAnnualReportData:
    """Deep data module: callers never build SQL or reconstruct evidence links."""

    def __init__(
        self,
        dsn: str,
        project_root: Path,
        *,
        embedding_model: str = DEFAULT_EMBEDDING_MODEL,
        reranker_model: str = DEFAULT_RERANKER_MODEL,
        rerank_candidate_k: int = 24,
        search_index_dir: Path | None = None,
        embedding_cache_dir: Path | None = None,
    ):
        self._dsn = dsn
        self._project_root = project_root.resolve()
        self._retriever = HybridRetriever(
            corpus_loader=self._search_corpus,
            index_dir=search_index_dir
            or self._project_root / "data" / "search_index",
            model_name=embedding_model,
            reranker_model_name=reranker_model,
            rerank_candidate_k=rerank_candidate_k,
            model_cache_dir=embedding_cache_dir
            or self._project_root / ".cache" / "fastembed",
        )

    @contextmanager
    def _connection(self) -> Iterator[psycopg.Connection]:
        with psycopg.connect(
            self._dsn,
            row_factory=dict_row,
            connect_timeout=5,
        ) as connection:
            connection.execute("SET TRANSACTION READ ONLY")
            yield connection

    def health(self) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT
                    current_setting('server_version') AS server_version,
                    current_database() AS database,
                    pg_size_pretty(pg_database_size(current_database())) AS size
                """
            ).fetchone()
        return {
            **_json_safe(row),
            "retrieval": self._retriever.status(),
        }

    def overview(self) -> dict[str, Any]:
        with self._connection() as connection:
            entity = connection.execute(
                """
                SELECT entity_id, stock_code, stock_exchange, name, short_name
                FROM annual_report.entities
                ORDER BY entity_id
                LIMIT 1
                """
            ).fetchone()
            counts = connection.execute(
                """
                SELECT
                    (SELECT count(*) FROM annual_report.filings) AS reports,
                    (SELECT count(*) FROM annual_report.pages) AS pages,
                    (SELECT count(*) FROM annual_report.report_tables) AS tables,
                    (SELECT count(*) FROM annual_report.table_cells) AS cells,
                    (SELECT count(*) FROM annual_report.financial_facts) AS facts
                """
            ).fetchone()
            quality = connection.execute(
                """
                SELECT status, count(*) AS count
                FROM annual_report.quality_checks
                GROUP BY status
                ORDER BY status
                """
            ).fetchall()
            years = connection.execute(
                """
                SELECT report_year
                FROM annual_report.filings
                ORDER BY report_year
                """
            ).fetchall()
        series = self.facts(
            concept_ids=list(CORE_CONCEPTS),
            years=[],
            scope="consolidated",
            current_only=True,
            limit=100,
        )
        key_metrics: dict[str, list[dict[str, Any]]] = {
            concept: [] for concept in CORE_CONCEPTS
        }
        for fact in series:
            key_metrics[fact["concept_id"]].append(fact)
        return {
            "entity": _json_safe(entity),
            "years": [row["report_year"] for row in years],
            "counts": _json_safe(counts),
            "quality": {row["status"]: row["count"] for row in quality},
            "concepts": concept_payload(),
            "key_metrics": key_metrics,
        }

    def facts(
        self,
        *,
        concept_ids: list[str],
        years: list[int],
        scope: str,
        current_only: bool,
        limit: int,
    ) -> list[dict[str, Any]]:
        conditions = ["ff.statement_scope = %s"]
        parameters: list[Any] = [scope]
        if concept_ids:
            unknown = sorted(set(concept_ids) - CONCEPTS.keys())
            if unknown:
                raise ValueError(f"Unknown concept ids: {', '.join(unknown)}")
            conditions.append("ff.concept_id = ANY(%s)")
            parameters.append(concept_ids)
        if years:
            conditions.append("f.report_year = ANY(%s)")
            parameters.append(years)
        if current_only:
            conditions.extend(
                [
                    "NOT ff.is_comparative",
                    "ff.period_end = make_date(f.report_year, 12, 31)",
                ]
            )
        parameters.append(limit)
        query = f"""
            SELECT
                ff.fact_id,
                f.report_year,
                ff.concept_id,
                ff.raw_label,
                ff.raw_value,
                ff.numeric_value,
                ff.normalized_value,
                ff.raw_unit,
                ff.normalized_unit,
                ff.period_start,
                ff.period_end,
                ff.period_type,
                ff.statement_type,
                ff.statement_scope,
                ff.period_label,
                ff.is_comparative,
                ff.is_restated,
                ff.version_status,
                ff.difference_from_superseded,
                ff.verification_status,
                ff.source_anchor,
                p.page_number,
                p.document_id,
                ff.table_id,
                ff.cell_id
            FROM annual_report.financial_facts AS ff
            JOIN annual_report.filings AS f ON f.filing_id = ff.filing_id
            JOIN annual_report.report_tables AS rt ON rt.table_id = ff.table_id
            JOIN annual_report.pages AS p ON p.page_id = rt.page_id
            WHERE {" AND ".join(conditions)}
            ORDER BY f.report_year, ff.concept_id, ff.period_end, ff.fact_id
            LIMIT %s
        """
        with self._connection() as connection:
            result = connection.execute(query, parameters).fetchall()
        return [_fact_payload(row) for row in result]

    def evidence(self, fact_id: str) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT
                    ff.*,
                    f.report_year,
                    f.source_url,
                    tc.row_index,
                    tc.column_index,
                    tc.bbox_x0 AS cell_x0,
                    tc.bbox_y0 AS cell_y0,
                    tc.bbox_x1 AS cell_x1,
                    tc.bbox_y1 AS cell_y1,
                    rt.title_context,
                    rt.raw_json_path,
                    rt.raw_csv_path,
                    p.page_number,
                    p.document_id,
                    sd.filename,
                    sd.sha256
                FROM annual_report.financial_facts AS ff
                JOIN annual_report.filings AS f ON f.filing_id = ff.filing_id
                JOIN annual_report.table_cells AS tc ON tc.cell_id = ff.cell_id
                JOIN annual_report.report_tables AS rt ON rt.table_id = ff.table_id
                JOIN annual_report.pages AS p ON p.page_id = rt.page_id
                JOIN annual_report.source_documents AS sd
                  ON sd.document_id = p.document_id
                WHERE ff.fact_id = %s
                """,
                (fact_id,),
            ).fetchone()
        return _evidence_payload(row) if row else None

    def table(self, table_id: str) -> dict[str, Any] | None:
        with self._connection() as connection:
            metadata = connection.execute(
                """
                SELECT
                    rt.*,
                    p.page_number,
                    p.document_id,
                    f.report_year
                FROM annual_report.report_tables AS rt
                JOIN annual_report.pages AS p ON p.page_id = rt.page_id
                JOIN annual_report.source_documents AS sd
                  ON sd.document_id = p.document_id
                JOIN annual_report.filings AS f ON f.filing_id = sd.filing_id
                WHERE rt.table_id = %s
                """,
                (table_id,),
            ).fetchone()
            if not metadata:
                return None
            cells = connection.execute(
                """
                SELECT
                    cell_id, row_index, column_index, raw_text, normalized_text,
                    is_header, bbox_x0, bbox_y0, bbox_x1, bbox_y1, source_anchor
                FROM annual_report.table_cells
                WHERE table_id = %s
                ORDER BY row_index, column_index
                """,
                (table_id,),
            ).fetchall()
        matrix: list[list[str | None]] = [
            [None for _ in range(metadata["column_count"])]
            for _ in range(metadata["row_count"])
        ]
        for cell in cells:
            matrix[cell["row_index"]][cell["column_index"]] = cell["raw_text"]
        return {
            "metadata": _json_safe(metadata),
            "matrix": matrix,
            "cells": _json_safe(cells),
        }

    def search(
        self, *, query: str, years: list[int], limit: int
    ) -> list[dict[str, Any]]:
        return self._retriever.search(
            query=query,
            years=years,
            limit=limit,
        )

    def _search_corpus(self) -> list[dict[str, Any]]:
        sql = """
            SELECT
                f.report_year,
                cb.page_id,
                cb.block_id,
                cb.block_index,
                cb.block_type,
                cb.content,
                cb.source_anchor,
                p.page_number,
                p.document_id
            FROM annual_report.content_blocks AS cb
            JOIN annual_report.pages AS p ON p.page_id = cb.page_id
            JOIN annual_report.source_documents AS sd
              ON sd.document_id = p.document_id
            JOIN annual_report.filings AS f ON f.filing_id = sd.filing_id
            ORDER BY cb.block_id
        """
        with self._connection() as connection:
            rows = connection.execute(sql).fetchall()
        return build_search_chunks(_json_safe(rows))

    def document_path(self, document_id: str) -> Path | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT local_path
                FROM annual_report.source_documents
                WHERE document_id = %s
                """,
                (document_id,),
            ).fetchone()
        if not row:
            return None
        resolved = (self._project_root / row["local_path"]).resolve()
        try:
            resolved.relative_to(self._project_root)
        except ValueError:
            return None
        return resolved if resolved.is_file() else None


def _fact_payload(row: dict[str, Any]) -> dict[str, Any]:
    payload = _json_safe(row)
    payload["concept_label"] = CONCEPTS.get(row["concept_id"], {}).get(
        "label", row["raw_label"]
    )
    payload["pdf_url"] = (
        f"/api/documents/{row['document_id']}/pdf#page={row['page_number']}"
    )
    return payload


def _evidence_payload(row: dict[str, Any]) -> dict[str, Any]:
    payload = _json_safe(row)
    payload["concept_label"] = CONCEPTS.get(row["concept_id"], {}).get(
        "label", row["raw_label"]
    )
    payload["pdf_url"] = (
        f"/api/documents/{row['document_id']}/pdf#page={row['page_number']}"
    )
    return payload


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, (Decimal, date, datetime)):
        return str(value)
    return value
