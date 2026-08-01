from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

import pymupdf

from .config import ProjectConfig, ReportSpec
from .financial import classify_statement, column_labels, detect_unit, extract_facts
from .util import (
    anchor,
    bbox_tuple,
    normalize_text,
    overlap_ratio,
    sha256_file,
    single_line,
    stable_id,
)


SECTION_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百\d]+[章节]|[一二三四五六七八九十]+、|\d+[、.．])"
)


@dataclass
class ProcessedReport:
    entity: dict[str, Any]
    filing: dict[str, Any]
    document: dict[str, Any]
    extraction_run: dict[str, Any]
    pages: list[dict[str, Any]] = field(default_factory=list)
    blocks: list[dict[str, Any]] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)
    cells: list[dict[str, Any]] = field(default_factory=list)
    facts: list[dict[str, Any]] = field(default_factory=list)
    quality_checks: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def process_report(config: ProjectConfig, spec: ReportSpec) -> ProcessedReport:
    pdf_path = config.raw_pdf_dir / spec.filename
    if not pdf_path.exists():
        raise FileNotFoundError(f"Missing PDF: {pdf_path}")

    output_dir = config.processed_dir / f"CATL_{spec.report_year}"
    table_output_dir = output_dir / "tables"
    table_output_dir.mkdir(parents=True, exist_ok=True)
    run_started = datetime.now(timezone.utc)
    run_id = stable_id(spec.document_id, run_started.isoformat(), prefix="run_")
    result = ProcessedReport(
        entity={
            "entity_id": config.entity.entity_id,
            "stock_code": config.entity.stock_code,
            "stock_exchange": config.entity.stock_exchange,
            "name": config.entity.name,
            "short_name": config.entity.short_name,
        },
        filing={
            "filing_id": spec.filing_id,
            "entity_id": config.entity.entity_id,
            "report_year": spec.report_year,
            "announcement_date": spec.announcement_date,
            "announcement_id": spec.announcement_id,
            "filing_type": "annual_report",
            "source_url": spec.source_url,
        },
        document={},
        extraction_run={
            "run_id": run_id,
            "filing_id": spec.filing_id,
            "extractor_name": "PyMuPDF dual-channel extractor",
            "extractor_version": pymupdf.__version__,
            "started_at": run_started.isoformat(),
            "completed_at": None,
            "configuration": json.dumps(
                {
                    "table_strategy": "lines_strict",
                    "text_format": "markdown+jsonl",
                    "evidence": "page+bbox+table+cell",
                },
                ensure_ascii=False,
            ),
            "status": "running",
        },
    )

    markdown_parts = [
        "---",
        f"title: 宁德时代 {spec.report_year} 年年度报告",
        f"entity_id: {config.entity.entity_id}",
        f"filing_id: {spec.filing_id}",
        f"document_id: {spec.document_id}",
        f"report_year: {spec.report_year}",
        f"source_url: {spec.source_url}",
        f"source_sha256: {sha256_file(pdf_path)}",
        "generated: true",
        "verified: false",
        "---",
        "",
        f"# 宁德时代 {spec.report_year} 年年度报告",
        "",
        "> 本文件是面向 Agent 的结构化转写。数字以原始 PDF 和表格事实库为准。",
        "",
    ]

    with pymupdf.open(pdf_path) as document:
        result.document = {
            "document_id": spec.document_id,
            "filing_id": spec.filing_id,
            "filename": pdf_path.name,
            "sha256": sha256_file(pdf_path),
            "byte_size": pdf_path.stat().st_size,
            "page_count": document.page_count,
            "media_type": "application/pdf",
            "local_path": pdf_path.relative_to(config.root).as_posix(),
        }
        active_statement: tuple[str | None, str | None] = (None, None)
        active_statement_page = -100
        active_unit: tuple[str | None, Any] = (None, None)
        period_labels_by_statement: dict[
            tuple[str, str, int], list[str]
        ] = {}

        for page_index in range(document.page_count):
            page = document[page_index]
            page_number = page_index + 1
            page_text = normalize_text(page.get_text("text", sort=True))
            statement_markers = _statement_markers(page)
            if page_number - active_statement_page > 5:
                active_statement = (None, None)
            detected_unit = detect_unit(page_text)
            if detected_unit[0]:
                active_unit = detected_unit

            page_id = stable_id(spec.document_id, page_number, prefix="page_")
            page_record = {
                "page_id": page_id,
                "document_id": spec.document_id,
                "page_number": page_number,
                "width": round(page.rect.width, 3),
                "height": round(page.rect.height, 3),
                "text_content": page_text,
                "char_count": len(page_text),
                "source_anchor": anchor(spec.document_id, page_number),
            }
            result.pages.append(page_record)

            page_tables = _extract_page_tables(
                page=page,
                page_id=page_id,
                document_id=spec.document_id,
                page_number=page_number,
                statement_type=active_statement[0],
                statement_scope=active_statement[1],
                statement_markers=statement_markers,
                raw_unit=active_unit[0],
                unit_multiplier=active_unit[1],
                output_dir=table_output_dir,
                project_root=config.root,
                warnings=result.warnings,
            )
            for table, cells in page_tables:
                result.tables.append(table)
                result.cells.extend(cells)
                statement_key = (
                    table.get("statement_type"),
                    table.get("statement_scope"),
                    int(table["column_count"]),
                )
                labels = column_labels(table["_matrix"], int(table["column_count"]))
                if all(statement_key) and any(labels):
                    period_labels_by_statement[statement_key] = labels
                elif all(statement_key):
                    labels = period_labels_by_statement.get(statement_key, labels)
                cells_by_position = {
                    (cell["row_index"], cell["column_index"]): cell for cell in cells
                }
                result.facts.extend(
                    extract_facts(
                        filing_id=spec.filing_id,
                        report_year=spec.report_year,
                        table=table,
                        cells_by_position=cells_by_position,
                        period_labels=labels,
                    )
                )
            if statement_markers:
                active_statement = statement_markers[-1][1]
                active_statement_page = page_number

            blocks = _extract_text_blocks(
                page=page,
                page_id=page_id,
                document_id=spec.document_id,
                page_number=page_number,
                table_bboxes=[
                    (
                        table["bbox_x0"],
                        table["bbox_y0"],
                        table["bbox_x1"],
                        table["bbox_y1"],
                    )
                    for table, _ in page_tables
                ],
            )
            result.blocks.extend(blocks)
            markdown_parts.extend(
                _markdown_page(
                    spec.document_id,
                    page_number,
                    blocks,
                    [table for table, _ in page_tables],
                )
            )

    (output_dir / "report.md").write_text(
        "\n".join(markdown_parts).rstrip() + "\n", encoding="utf-8"
    )
    _write_jsonl(output_dir / "pages.jsonl", result.pages)
    _write_jsonl(output_dir / "blocks.jsonl", result.blocks)
    _write_jsonl(
        output_dir / "table_index.jsonl",
        [{key: value for key, value in table.items() if key != "_matrix"} for table in result.tables],
    )
    _write_jsonl(output_dir / "financial_facts.jsonl", result.facts)

    result.extraction_run["completed_at"] = datetime.now(timezone.utc).isoformat()
    result.extraction_run["status"] = "completed"
    manifest = {
        "entity": result.entity,
        "filing": result.filing,
        "document": result.document,
        "extraction_run": result.extraction_run,
        "outputs": {
            "markdown": "report.md",
            "pages": "pages.jsonl",
            "blocks": "blocks.jsonl",
            "table_index": "table_index.jsonl",
            "tables_dir": "tables",
            "financial_facts": "financial_facts.jsonl",
        },
        "counts": {
            "pages": len(result.pages),
            "blocks": len(result.blocks),
            "tables": len(result.tables),
            "cells": len(result.cells),
            "financial_facts": len(result.facts),
            "standardized_facts": sum(
                1 for fact in result.facts if fact.get("concept_id")
            ),
        },
        "warnings": result.warnings,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result


def _extract_page_tables(
    *,
    page: pymupdf.Page,
    page_id: str,
    document_id: str,
    page_number: int,
    statement_type: str | None,
    statement_scope: str | None,
    statement_markers: list[
        tuple[float, tuple[str | None, str | None]]
    ],
    raw_unit: str | None,
    unit_multiplier: Any,
    output_dir: Path,
    project_root: Path,
    warnings: list[str],
) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    extracted: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    try:
        finder = page.find_tables(strategy="lines_strict")
        found_tables = list(finder.tables)
    except Exception as exc:
        warnings.append(f"page {page_number}: table detection failed: {exc!r}")
        return extracted

    for table_index, table_object in enumerate(found_tables):
        try:
            matrix = table_object.extract()
        except Exception as exc:
            warnings.append(
                f"page {page_number} table {table_index}: extraction failed: {exc!r}"
            )
            continue
        row_count = len(matrix)
        column_count = max((len(row) for row in matrix), default=0)
        if row_count < 2 or column_count < 2:
            continue
        table_id = stable_id(document_id, page_number, table_index, prefix="table_")
        bbox = bbox_tuple(table_object.bbox)
        if bbox is None:
            continue
        context_rect = pymupdf.Rect(
            max(0, bbox[0] - 10),
            max(0, bbox[1] - 100),
            min(page.rect.width, bbox[2] + 10),
            bbox[1],
        )
        title_context = single_line(page.get_textbox(context_rect))
        preceding_markers = [
            marker for marker in statement_markers if marker[0] <= bbox[1] + 5
        ]
        local_statement = (
            preceding_markers[-1][1]
            if preceding_markers
            else classify_statement(title_context)
        )
        effective_type = local_statement[0] or statement_type
        effective_scope = local_statement[1] or statement_scope
        local_unit = detect_unit(title_context)
        effective_unit = local_unit[0] or raw_unit
        effective_multiplier = local_unit[1] or unit_multiplier
        raw_json_path = output_dir / f"{table_id}.json"
        raw_csv_path = output_dir / f"{table_id}.csv"

        table_record = {
            "table_id": table_id,
            "page_id": page_id,
            "table_index": table_index,
            "title_context": title_context,
            "statement_type": effective_type,
            "statement_scope": effective_scope,
            "raw_unit": effective_unit,
            "unit_multiplier": (
                str(effective_multiplier) if effective_multiplier is not None else None
            ),
            "row_count": row_count,
            "column_count": column_count,
            "bbox_x0": bbox[0],
            "bbox_y0": bbox[1],
            "bbox_x1": bbox[2],
            "bbox_y1": bbox[3],
            "raw_json_path": raw_json_path.relative_to(project_root).as_posix(),
            "raw_csv_path": raw_csv_path.relative_to(project_root).as_posix(),
            "source_anchor": anchor(
                document_id, page_number, "table", table_id
            ),
            "extraction_confidence": "0.8500",
            "_matrix": matrix,
        }
        cells = _table_cells(
            table_object=table_object,
            matrix=matrix,
            table_id=table_id,
            document_id=document_id,
            page_number=page_number,
        )
        raw_json_path.write_text(
            json.dumps(
                {
                    "table": {
                        key: value for key, value in table_record.items() if key != "_matrix"
                    },
                    "matrix": matrix,
                    "cells": cells,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        with raw_csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerows(matrix)
        extracted.append((table_record, cells))
    return extracted


def _statement_markers(
    page: pymupdf.Page,
) -> list[tuple[float, tuple[str | None, str | None]]]:
    markers: list[tuple[float, tuple[str | None, str | None]]] = []
    for block in page.get_text("blocks", sort=True):
        if len(block) < 5:
            continue
        y0 = float(block[1])
        for raw_line in str(block[4]).splitlines():
            statement = classify_statement(raw_line)
            if statement[0]:
                markers.append((y0, statement))
    markers.sort(key=lambda item: item[0])
    return markers


def _table_cells(
    *,
    table_object: Any,
    matrix: list[list[str | None]],
    table_id: str,
    document_id: str,
    page_number: int,
) -> list[dict[str, Any]]:
    rows = getattr(table_object, "rows", [])
    cells: list[dict[str, Any]] = []
    for row_index, row in enumerate(matrix):
        geometry_row = rows[row_index].cells if row_index < len(rows) else []
        for column_index, raw_text in enumerate(row):
            geometry = (
                bbox_tuple(geometry_row[column_index])
                if column_index < len(geometry_row)
                else None
            )
            cell_id = stable_id(table_id, row_index, column_index, prefix="cell_")
            record = {
                "cell_id": cell_id,
                "table_id": table_id,
                "row_index": row_index,
                "column_index": column_index,
                "raw_text": raw_text,
                "normalized_text": single_line(raw_text),
                "is_header": row_index < 2,
                "bbox_x0": geometry[0] if geometry else None,
                "bbox_y0": geometry[1] if geometry else None,
                "bbox_x1": geometry[2] if geometry else None,
                "bbox_y1": geometry[3] if geometry else None,
                "source_anchor": anchor(
                    document_id,
                    page_number,
                    "table",
                    table_id,
                    "cell",
                    f"r{row_index}c{column_index}",
                ),
            }
            cells.append(record)
    return cells


def _extract_text_blocks(
    *,
    page: pymupdf.Page,
    page_id: str,
    document_id: str,
    page_number: int,
    table_bboxes: list[tuple[float, float, float, float]],
) -> list[dict[str, Any]]:
    payload = page.get_text("dict", sort=True)
    source_blocks = [
        block for block in payload.get("blocks", []) if block.get("type") == 0
    ]
    sizes = []
    for block in source_blocks:
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                if single_line(span.get("text")):
                    sizes.append(float(span.get("size", 0)))
    body_size = median(sizes) if sizes else 10.0
    output: list[dict[str, Any]] = []
    for block_index, block in enumerate(source_blocks):
        bbox = bbox_tuple(block.get("bbox"))
        if bbox is None:
            continue
        if any(overlap_ratio(bbox, table_bbox) >= 0.45 for table_bbox in table_bboxes):
            continue
        text_parts = []
        max_size = 0.0
        is_bold = False
        for line in block.get("lines", []):
            line_text = "".join(
                span.get("text", "") for span in line.get("spans", [])
            )
            if single_line(line_text):
                text_parts.append(line_text.strip())
            for span in line.get("spans", []):
                max_size = max(max_size, float(span.get("size", 0)))
                font = str(span.get("font", "")).lower()
                is_bold = is_bold or "bold" in font or "黑体" in font
        content = normalize_text("\n".join(text_parts))
        if not content:
            continue
        heading_level = _heading_level(content, max_size, body_size, is_bold)
        block_id = stable_id(page_id, block_index, prefix="block_")
        output.append(
            {
                "block_id": block_id,
                "page_id": page_id,
                "block_index": block_index,
                "block_type": "heading" if heading_level else "paragraph",
                "content": content,
                "heading_level": heading_level,
                "bbox_x0": bbox[0],
                "bbox_y0": bbox[1],
                "bbox_x1": bbox[2],
                "bbox_y1": bbox[3],
                "source_anchor": anchor(
                    document_id, page_number, "block", block_id
                ),
            }
        )
    return output


def _heading_level(
    content: str, max_size: float, body_size: float, is_bold: bool
) -> int | None:
    line = single_line(content)
    if len(line) > 100:
        return None
    if re.match(r"^第[一二三四五六七八九十百\d]+节", line):
        return 2
    if re.match(r"^[一二三四五六七八九十]+、", line):
        return 3
    if SECTION_RE.match(line) and (is_bold or max_size >= body_size * 1.08):
        return 4
    if max_size >= body_size * 1.35:
        return 2
    if is_bold and max_size >= body_size * 1.12:
        return 3
    return None


def _markdown_page(
    document_id: str,
    page_number: int,
    blocks: list[dict[str, Any]],
    tables: list[dict[str, Any]],
) -> list[str]:
    events: list[tuple[float, str, dict[str, Any]]] = []
    for block in blocks:
        events.append((float(block["bbox_y0"]), "block", block))
    for table in tables:
        events.append((float(table["bbox_y0"]), "table", table))
    events.sort(key=lambda item: item[0])
    output = [
        "",
        f"<!-- page: {page_number}; source: {anchor(document_id, page_number)} -->",
        f"## PDF 第 {page_number} 页",
        "",
    ]
    for _, event_type, item in events:
        if event_type == "table":
            output.extend(
                [
                    f"<!-- source: {item['source_anchor']} -->",
                    f"[[table:{item['table_id']}]]",
                    "",
                ]
            )
            continue
        output.append(f"<!-- source: {item['source_anchor']} -->")
        if item["heading_level"]:
            level = min(6, max(3, int(item["heading_level"]) + 1))
            output.append(f"{'#' * level} {single_line(item['content'])}")
        else:
            output.append(item["content"])
        output.append("")
    return output


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
