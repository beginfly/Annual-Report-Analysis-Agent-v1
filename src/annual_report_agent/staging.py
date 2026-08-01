from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path
from typing import Any

from .extractor import ProcessedReport
from .financial import link_fact_versions


TABLE_COLUMNS = {
    "entities": ["entity_id", "stock_code", "stock_exchange", "name", "short_name"],
    "filings": [
        "filing_id",
        "entity_id",
        "report_year",
        "announcement_date",
        "announcement_id",
        "filing_type",
        "source_url",
    ],
    "source_documents": [
        "document_id",
        "filing_id",
        "filename",
        "sha256",
        "byte_size",
        "page_count",
        "media_type",
        "local_path",
    ],
    "extraction_runs": [
        "run_id",
        "filing_id",
        "extractor_name",
        "extractor_version",
        "started_at",
        "completed_at",
        "configuration",
        "status",
    ],
    "pages": [
        "page_id",
        "document_id",
        "page_number",
        "width",
        "height",
        "text_content",
        "char_count",
        "source_anchor",
    ],
    "content_blocks": [
        "block_id",
        "page_id",
        "block_index",
        "block_type",
        "content",
        "heading_level",
        "bbox_x0",
        "bbox_y0",
        "bbox_x1",
        "bbox_y1",
        "source_anchor",
    ],
    "report_tables": [
        "table_id",
        "page_id",
        "table_index",
        "title_context",
        "statement_type",
        "statement_scope",
        "raw_unit",
        "unit_multiplier",
        "row_count",
        "column_count",
        "bbox_x0",
        "bbox_y0",
        "bbox_x1",
        "bbox_y1",
        "raw_json_path",
        "raw_csv_path",
        "source_anchor",
        "extraction_confidence",
    ],
    "table_cells": [
        "cell_id",
        "table_id",
        "row_index",
        "column_index",
        "raw_text",
        "normalized_text",
        "is_header",
        "bbox_x0",
        "bbox_y0",
        "bbox_x1",
        "bbox_y1",
        "source_anchor",
    ],
    "financial_facts": [
        "fact_id",
        "filing_id",
        "table_id",
        "cell_id",
        "concept_id",
        "raw_label",
        "raw_value",
        "numeric_value",
        "normalized_value",
        "raw_unit",
        "normalized_unit",
        "currency",
        "period_start",
        "period_end",
        "period_type",
        "statement_type",
        "statement_scope",
        "period_label",
        "is_comparative",
        "is_restated",
        "supersedes_fact_id",
        "version_status",
        "difference_from_superseded",
        "source_anchor",
        "extraction_confidence",
        "verification_status",
    ],
    "quality_checks": [
        "check_id",
        "filing_id",
        "check_type",
        "status",
        "message",
        "inputs",
        "result",
        "created_at",
    ],
}


def write_staging(
    output_dir: Path,
    reports: list[ProcessedReport],
    schema_path: Path | None = None,
) -> dict[str, int]:
    output_dir.mkdir(parents=True, exist_ok=True)
    all_facts = [fact for report in reports for fact in report.facts]
    link_fact_versions(all_facts)
    rows = {
        "entities": [reports[0].entity] if reports else [],
        "filings": [report.filing for report in reports],
        "source_documents": [report.document for report in reports],
        "extraction_runs": [report.extraction_run for report in reports],
        "pages": [row for report in reports for row in report.pages],
        "content_blocks": [row for report in reports for row in report.blocks],
        "report_tables": [
            {key: value for key, value in row.items() if key != "_matrix"}
            for report in reports
            for row in report.tables
        ],
        "table_cells": [row for report in reports for row in report.cells],
        "financial_facts": all_facts,
        "quality_checks": [
            row for report in reports for row in report.quality_checks
        ],
    }
    counts: dict[str, int] = {}
    for table_name, columns in TABLE_COLUMNS.items():
        path = output_dir / f"{table_name}.csv"
        table_rows = rows[table_name]
        counts[table_name] = len(table_rows)
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=columns, extrasaction="ignore", lineterminator="\n"
            )
            writer.writeheader()
            for row in table_rows:
                writer.writerow(_csv_row(row, columns))
    (output_dir / "staging_manifest.json").write_text(
        json.dumps(
            {
                "format": "PostgreSQL COPY-compatible CSV",
                "schema": "annual_report",
                "counts": counts,
                "load_order": list(TABLE_COLUMNS),
                "retained_sql": {
                    "schema": "001_schema.sql" if schema_path else None,
                    "data": "002_data.sql",
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    if schema_path:
        shutil.copyfile(schema_path, output_dir / "001_schema.sql")
    _write_data_sql(output_dir, counts)
    return counts


def _csv_row(row: dict[str, Any], columns: list[str]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for column in columns:
        value = row.get(column)
        if isinstance(value, bool):
            output[column] = "true" if value else "false"
        elif isinstance(value, (dict, list)):
            output[column] = json.dumps(value, ensure_ascii=False)
        elif value is None:
            output[column] = ""
        else:
            output[column] = value
    return output


def _write_data_sql(output_dir: Path, counts: dict[str, int]) -> None:
    """Retain a replayable psql data script alongside the normalized CSV files."""
    sql_path = output_dir / "002_data.sql"
    with sql_path.open("w", encoding="utf-8", newline="\n") as target:
        target.write(
            "-- Generated by annual-report-data. Execute with psql after 001_schema.sql.\n"
            "\\set ON_ERROR_STOP on\n"
            "BEGIN;\n"
            "SET client_encoding = 'UTF8';\n"
        )
        for table_name, columns in TABLE_COLUMNS.items():
            target.write(
                f"\n-- {table_name}: {counts[table_name]} rows\n"
                f"COPY annual_report.{table_name} ({', '.join(columns)}) "
                "FROM STDIN WITH (FORMAT CSV, HEADER TRUE, NULL '');\n"
            )
            csv_path = output_dir / f"{table_name}.csv"
            with csv_path.open("r", encoding="utf-8", newline="") as source:
                while chunk := source.read(1024 * 1024):
                    target.write(chunk)
            target.write("\\.\n")
        target.write("\nCOMMIT;\n")
