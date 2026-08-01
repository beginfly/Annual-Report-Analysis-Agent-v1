from __future__ import annotations

from pathlib import Path

import psycopg

from .staging import TABLE_COLUMNS


def load_postgres(project_root: Path, dsn: str, truncate: bool = False) -> None:
    migration = project_root / "database" / "migrations" / "001_initial.sql"
    staging = project_root / "data" / "staging" / "postgres"
    with psycopg.connect(dsn) as connection:
        with connection.cursor() as cursor:
            cursor.execute(migration.read_text(encoding="utf-8"))
            if truncate:
                cursor.execute(
                    """
                    TRUNCATE TABLE
                        annual_report.quality_checks,
                        annual_report.financial_facts,
                        annual_report.table_cells,
                        annual_report.report_tables,
                        annual_report.content_blocks,
                        annual_report.pages,
                        annual_report.extraction_runs,
                        annual_report.source_documents,
                        annual_report.filings,
                        annual_report.entities
                    CASCADE
                    """
                )
            for table_name, columns in TABLE_COLUMNS.items():
                csv_path = staging / f"{table_name}.csv"
                if not csv_path.exists():
                    raise FileNotFoundError(f"Missing staging file: {csv_path}")
                column_sql = ", ".join(columns)
                copy_sql = (
                    f"COPY annual_report.{table_name} ({column_sql}) "
                    "FROM STDIN WITH (FORMAT CSV, HEADER TRUE, NULL '')"
                )
                with cursor.copy(copy_sql) as copy:
                    with csv_path.open("rb") as source:
                        while chunk := source.read(1024 * 1024):
                            copy.write(chunk)
        connection.commit()

