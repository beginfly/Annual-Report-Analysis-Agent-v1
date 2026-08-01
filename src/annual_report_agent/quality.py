from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from .extractor import ProcessedReport
from .util import stable_id


def run_quality_checks(reports: list[ProcessedReport], output_dir: Path) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    checks = []
    for report in reports:
        filing_id = report.filing["filing_id"]
        checks.extend(
            [
                _check(
                    filing_id,
                    "pages_extracted",
                    "pass" if len(report.pages) == report.document["page_count"] else "fail",
                    f"{len(report.pages)}/{report.document['page_count']} pages extracted",
                    {},
                    {"pages": len(report.pages)},
                    now,
                ),
                _check(
                    filing_id,
                    "tables_extracted",
                    "pass" if report.tables else "fail",
                    f"{len(report.tables)} tables extracted",
                    {},
                    {"tables": len(report.tables), "cells": len(report.cells)},
                    now,
                ),
                _check(
                    filing_id,
                    "financial_facts_extracted",
                    "pass" if report.facts else "warn",
                    f"{len(report.facts)} financial fact candidates extracted",
                    {},
                    {
                        "facts": len(report.facts),
                        "standardized": sum(
                            1 for fact in report.facts if fact.get("concept_id")
                        ),
                    },
                    now,
                ),
            ]
        )
        balance = _balance_check(report, now)
        if balance:
            checks.append(balance)
        report.quality_checks.extend(
            check for check in checks if check["filing_id"] == filing_id
        )

    summary = {
        "generated_at": now,
        "status_counts": {
            status: sum(1 for check in checks if check["status"] == status)
            for status in ("pass", "warn", "fail")
        },
        "checks": checks,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "data_quality.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "# 数据处理质量报告",
        "",
        f"生成时间：{now}",
        "",
        "| 年报 | 检查 | 状态 | 结果 |",
        "|---|---|---|---|",
    ]
    for check in checks:
        lines.append(
            f"| {check['filing_id']} | {check['check_type']} | "
            f"{check['status']} | {check['message']} |"
        )
    (output_dir / "data_quality.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    return summary


def _balance_check(report: ProcessedReport, now: str) -> dict[str, Any] | None:
    facts = [
        fact
        for fact in report.facts
        if fact.get("concept_id")
        and fact["statement_scope"] == "consolidated"
        and not fact["is_comparative"]
        and fact.get("normalized_value")
    ]
    values = {}
    for fact in facts:
        values.setdefault(fact["concept_id"], Decimal(fact["normalized_value"]))
    if not {"total_assets", "total_liabilities", "total_equity"} <= values.keys():
        return _check(
            report.filing["filing_id"],
            "balance_equation",
            "warn",
            "Insufficient standardized facts for assets = liabilities + equity",
            {},
            {"available_concepts": sorted(values)},
            now,
        )
    difference = values["total_assets"] - (
        values["total_liabilities"] + values["total_equity"]
    )
    tolerance = Decimal("10000")
    return _check(
        report.filing["filing_id"],
        "balance_equation",
        "pass" if abs(difference) <= tolerance else "fail",
        f"assets - liabilities - equity = {difference} CNY",
        {
            "total_assets": str(values["total_assets"]),
            "total_liabilities": str(values["total_liabilities"]),
            "total_equity": str(values["total_equity"]),
        },
        {"difference": str(difference), "tolerance": str(tolerance)},
        now,
    )


def _check(
    filing_id: str,
    check_type: str,
    status: str,
    message: str,
    inputs: dict[str, Any],
    result: dict[str, Any],
    created_at: str,
) -> dict[str, Any]:
    return {
        "check_id": stable_id(filing_id, check_type, prefix="check_"),
        "filing_id": filing_id,
        "check_type": check_type,
        "status": status,
        "message": message,
        "inputs": inputs,
        "result": result,
        "created_at": created_at,
    }

