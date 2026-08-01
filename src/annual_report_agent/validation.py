from __future__ import annotations

import csv
import hashlib
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .config import ProjectConfig
from .staging import TABLE_COLUMNS


CORE_CONCEPTS = (
    "total_assets",
    "total_liabilities",
    "total_equity",
    "operating_revenue",
    "net_profit_parent",
    "net_cash_operating",
)


def validate_staging(config: ProjectConfig) -> dict[str, Any]:
    staging_dir = config.staging_dir
    errors: list[str] = []
    rows: dict[str, list[dict[str, str]]] = {}
    counts: dict[str, int] = {}

    manifest_path = staging_dir / "staging_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for table_name, expected_columns in TABLE_COLUMNS.items():
        csv_path = staging_dir / f"{table_name}.csv"
        with csv_path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != expected_columns:
                errors.append(
                    f"{table_name}: columns {reader.fieldnames!r} "
                    f"do not match {expected_columns!r}"
                )
            table_rows = list(reader)
        rows[table_name] = table_rows
        counts[table_name] = len(table_rows)
        expected_count = manifest["counts"].get(table_name)
        if expected_count != len(table_rows):
            errors.append(
                f"{table_name}: manifest={expected_count}, csv={len(table_rows)}"
            )
        _check_primary_key(table_name, table_rows, expected_columns[0], errors)

    _check_reference(rows, "filings", "entity_id", "entities", "entity_id", errors)
    _check_reference(
        rows, "source_documents", "filing_id", "filings", "filing_id", errors
    )
    _check_reference(
        rows, "extraction_runs", "filing_id", "filings", "filing_id", errors
    )
    _check_reference(
        rows, "pages", "document_id", "source_documents", "document_id", errors
    )
    _check_reference(
        rows, "content_blocks", "page_id", "pages", "page_id", errors
    )
    _check_reference(
        rows, "report_tables", "page_id", "pages", "page_id", errors
    )
    _check_reference(
        rows, "table_cells", "table_id", "report_tables", "table_id", errors
    )
    for column, parent_table, parent_column in (
        ("filing_id", "filings", "filing_id"),
        ("table_id", "report_tables", "table_id"),
        ("cell_id", "table_cells", "cell_id"),
        ("supersedes_fact_id", "financial_facts", "fact_id"),
    ):
        _check_reference(
            rows,
            "financial_facts",
            column,
            parent_table,
            parent_column,
            errors,
            nullable=column == "supersedes_fact_id",
        )
    _check_reference(
        rows,
        "quality_checks",
        "filing_id",
        "filings",
        "filing_id",
        errors,
        nullable=True,
    )

    for fact in rows["financial_facts"]:
        if fact["supersedes_fact_id"] == fact["fact_id"]:
            errors.append(f"{fact['fact_id']}: fact cannot supersede itself")
        for column in ("numeric_value", "normalized_value"):
            value = fact[column]
            if not value:
                continue
            try:
                parsed = Decimal(value)
            except InvalidOperation:
                errors.append(f"{fact['fact_id']}: invalid {column}={value!r}")
                continue
            digits = len(parsed.as_tuple().digits)
            scale = max(0, -parsed.as_tuple().exponent)
            if digits > 38 or scale > 10:
                errors.append(
                    f"{fact['fact_id']}: {column} exceeds numeric(38,10)"
                )
        if not fact["source_anchor"].startswith("annual-report://"):
            errors.append(f"{fact['fact_id']}: invalid source anchor")
    for table_rows in rows.values():
        for row in table_rows:
            if any("\x00" in value for value in row.values() if value):
                errors.append("PostgreSQL text fields cannot contain NUL bytes")
                break
    fact_positions = {
        fact["fact_id"]: position
        for position, fact in enumerate(rows["financial_facts"])
    }
    for position, fact in enumerate(rows["financial_facts"]):
        superseded = fact["supersedes_fact_id"]
        if superseded and fact_positions[superseded] >= position:
            errors.append(
                f"{fact['fact_id']}: superseded fact must appear earlier "
                "for immediate PostgreSQL foreign-key checks"
            )

    migration_path = config.root / "database" / "migrations" / "001_initial.sql"
    schema_snapshot = staging_dir / "001_schema.sql"
    if _sha256(migration_path) != _sha256(schema_snapshot):
        errors.append("001_schema.sql does not match the current migration")

    data_sql = staging_dir / "002_data.sql"
    copy_tables: list[str] = []
    terminators = 0
    with data_sql.open("r", encoding="utf-8", newline="") as handle:
        for line in handle:
            if line.startswith("COPY annual_report."):
                copy_tables.append(line.split(".", 1)[1].split(" ", 1)[0])
            elif line.rstrip("\r\n") == r"\.":
                terminators += 1
    if copy_tables != list(TABLE_COLUMNS):
        errors.append(f"002_data.sql COPY order is invalid: {copy_tables!r}")
    if terminators != len(TABLE_COLUMNS):
        errors.append(
            f"002_data.sql has {terminators} COPY terminators; "
            f"expected {len(TABLE_COLUMNS)}"
        )

    key_facts = _canonical_key_facts(rows, errors)
    _write_key_fact_audit(config.generated_report_dir, key_facts)

    result = {
        "status": "pass" if not errors else "fail",
        "checks": {
            "csv_headers_and_counts": "pass",
            "primary_keys": "pass",
            "foreign_keys": "pass",
            "numeric_precision": "pass",
            "source_anchors": "pass",
            "canonical_key_facts": "pass",
            "postgres_text_compatibility": "pass",
            "schema_snapshot": "pass",
            "data_sql_copy_sections": "pass",
        },
        "counts": counts,
        "errors": errors,
    }
    if errors:
        result["checks"] = {
            key: "see errors" for key in result["checks"]
        }
    config.generated_report_dir.mkdir(parents=True, exist_ok=True)
    (config.generated_report_dir / "staging_validation.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if errors:
        raise RuntimeError(
            "PostgreSQL staging validation failed:\n- " + "\n- ".join(errors[:20])
        )
    return result


def _canonical_key_facts(
    rows: dict[str, list[dict[str, str]]],
    errors: list[str],
) -> list[dict[str, str]]:
    report_years = {
        filing["filing_id"]: filing["report_year"]
        for filing in rows["filings"]
    }
    selected: list[dict[str, str]] = []
    for filing_id, report_year in report_years.items():
        period_end = f"{report_year}-12-31"
        for concept_id in CORE_CONCEPTS:
            matches = [
                fact
                for fact in rows["financial_facts"]
                if fact["filing_id"] == filing_id
                and fact["concept_id"] == concept_id
                and fact["statement_scope"] == "consolidated"
                and fact["is_comparative"] == "false"
                and fact["period_end"] == period_end
            ]
            if len(matches) != 1:
                errors.append(
                    f"{filing_id}/{concept_id}: expected one canonical current "
                    f"fact, found {len(matches)}"
                )
                continue
            selected.append({"report_year": report_year, **matches[0]})
    selected.sort(key=lambda row: (row["report_year"], row["concept_id"]))
    return selected


def _write_key_fact_audit(
    output_dir: Path,
    facts: list[dict[str, str]],
) -> None:
    columns = [
        "report_year",
        "concept_id",
        "raw_label",
        "normalized_value",
        "normalized_unit",
        "period_end",
        "statement_scope",
        "source_anchor",
    ]
    csv_path = output_dir / "key_fact_audit.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(facts)
    lines = [
        "# 核心财务事实审计表",
        "",
        "筛选口径：合并报表、当期、报告年末；数值已换算为人民币元。",
        "",
        "| 年度 | 概念 | 原始标签 | 标准化值 | 期间 | 来源锚点 |",
        "|---:|---|---|---:|---|---|",
    ]
    for fact in facts:
        lines.append(
            f"| {fact['report_year']} | {fact['concept_id']} | "
            f"{fact['raw_label']} | {fact['normalized_value']} | "
            f"{fact['period_end']} | `{fact['source_anchor']}` |"
        )
    (output_dir / "key_fact_audit.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


def _check_primary_key(
    table_name: str,
    table_rows: list[dict[str, str]],
    key: str,
    errors: list[str],
) -> None:
    values = [row[key] for row in table_rows]
    blanks = sum(not value for value in values)
    duplicates = len(values) - len(set(values))
    if blanks:
        errors.append(f"{table_name}.{key}: {blanks} blank primary keys")
    if duplicates:
        errors.append(f"{table_name}.{key}: {duplicates} duplicate primary keys")


def _check_reference(
    rows: dict[str, list[dict[str, str]]],
    child_table: str,
    child_column: str,
    parent_table: str,
    parent_column: str,
    errors: list[str],
    *,
    nullable: bool = False,
) -> None:
    parent_values = {row[parent_column] for row in rows[parent_table]}
    missing = {
        row[child_column]
        for row in rows[child_table]
        if row[child_column]
        and row[child_column] not in parent_values
    }
    blanks = sum(not row[child_column] for row in rows[child_table])
    if missing:
        errors.append(
            f"{child_table}.{child_column}: {len(missing)} missing references "
            f"to {parent_table}.{parent_column}"
        )
    if blanks and not nullable:
        errors.append(f"{child_table}.{child_column}: {blanks} null references")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()
