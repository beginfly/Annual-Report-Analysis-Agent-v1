from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any

from .util import parse_decimal, single_line, stable_id


STATEMENT_PATTERNS = (
    (
        "consolidated_balance_sheet",
        "consolidated",
        re.compile(
            r"^(?:.*有限公司\s*)?(?:\d+[、.．]\s*)?"
            r"合并资产负债表(?:[（(]?续[）)]?)?$"
        ),
    ),
    (
        "parent_balance_sheet",
        "parent",
        re.compile(
            r"^(?:.*有限公司\s*)?(?:\d+[、.．]\s*)?"
            r"母公司资产负债表(?:[（(]?续[）)]?)?$"
        ),
    ),
    (
        "consolidated_income_statement",
        "consolidated",
        re.compile(
            r"^(?:.*有限公司\s*)?(?:\d+[、.．]\s*)?"
            r"合并利润表(?:[（(]?续[）)]?)?$"
        ),
    ),
    (
        "parent_income_statement",
        "parent",
        re.compile(
            r"^(?:.*有限公司\s*)?(?:\d+[、.．]\s*)?"
            r"母公司利润表(?:[（(]?续[）)]?)?$"
        ),
    ),
    (
        "consolidated_cash_flow_statement",
        "consolidated",
        re.compile(
            r"^(?:.*有限公司\s*)?(?:\d+[、.．]\s*)?"
            r"合并现金流量表(?:[（(]?续[）)]?)?$"
        ),
    ),
    (
        "parent_cash_flow_statement",
        "parent",
        re.compile(
            r"^(?:.*有限公司\s*)?(?:\d+[、.．]\s*)?"
            r"母公司现金流量表(?:[（(]?续[）)]?)?$"
        ),
    ),
)

UNIT_MULTIPLIERS = {
    "元": Decimal("1"),
    "千元": Decimal("1000"),
    "万元": Decimal("10000"),
    "百万元": Decimal("1000000"),
    "亿元": Decimal("100000000"),
}

CONCEPTS = {
    "资产总计": "total_assets",
    "负债合计": "total_liabilities",
    "所有者权益合计": "total_equity",
    "股东权益合计": "total_equity",
    "负债和所有者权益总计": "liabilities_and_equity",
    "负债和股东权益总计": "liabilities_and_equity",
    "营业收入": "operating_revenue",
    "营业总收入": "total_operating_revenue",
    "营业成本": "operating_cost",
    "营业利润": "operating_profit",
    "利润总额": "profit_before_tax",
    "净利润": "net_profit",
    "归属于母公司股东的净利润": "net_profit_parent",
    "归属于上市公司股东的净利润": "net_profit_parent",
    "经营活动产生的现金流量净额": "net_cash_operating",
    "投资活动产生的现金流量净额": "net_cash_investing",
    "筹资活动产生的现金流量净额": "net_cash_financing",
    "现金及现金等价物净增加额": "net_increase_cash",
    "期末现金及现金等价物余额": "ending_cash",
}


def classify_statement(text: str) -> tuple[str | None, str | None]:
    for raw_line in str(text).splitlines() or [str(text)]:
        line = single_line(raw_line)
        for statement_type, scope, pattern in STATEMENT_PATTERNS:
            if pattern.fullmatch(line):
                return statement_type, scope
    return None, None


def detect_unit(text: str) -> tuple[str | None, Decimal | None]:
    match = re.search(r"单位\s*[：:]\s*(人民币)?\s*(亿元|百万元|万元|千元|元)", text)
    if not match:
        return None, None
    unit = match.group(2)
    return unit, UNIT_MULTIPLIERS[unit]


def normalize_label(label: str) -> str:
    value = single_line(label)
    value = re.sub(r"^[（(]?[一二三四五六七八九十\d]+[）)、.．]?\s*", "", value)
    value = value.replace("其中：", "").replace("其中:", "")
    return re.sub(r"\s+", "", value)


def concept_for(label: str) -> str | None:
    normalized = normalize_label(label)
    return CONCEPTS.get(normalized)


def column_labels(matrix: list[list[str | None]], column_count: int) -> list[str]:
    labels: list[str] = []
    header_rows = matrix[: min(6, len(matrix))]
    period_pattern = re.compile(
        r"20\d{2}|本期|上期|本年|上年|期末|期初|年末|年初|本报告期"
    )
    for column_index in range(column_count):
        parts = []
        for row in header_rows:
            if column_index < len(row):
                text = single_line(row[column_index])
                if text and period_pattern.search(text) and text not in parts:
                    parts.append(text)
        labels.append(" / ".join(parts))
    return labels


def infer_period(
    period_label: str,
    report_year: int,
    statement_type: str,
) -> tuple[str | None, str | None, str, bool, bool]:
    label = single_line(period_label)
    compact = re.sub(r"\s+", "", label)
    restated = any(token in label for token in ("调整后", "重述", "经重列"))
    if "balance_sheet" in statement_type:
        explicit_date = re.search(
            r"(20\d{2})年(\d{1,2})月(\d{1,2})日", compact
        )
        if explicit_date:
            year, month, day = map(int, explicit_date.groups())
            if month == 1 and day == 1:
                period_end = date(year - 1, 12, 31)
            else:
                period_end = date(year, month, day)
            comparative = period_end != date(report_year, 12, 31)
            return (
                None,
                period_end.isoformat(),
                "instant",
                comparative,
                restated,
            )
    years = [int(value) for value in re.findall(r"(20\d{2})", label)]
    if years:
        year = years[-1]
    elif any(token in label for token in ("上年", "期初", "年初", "上期")):
        year = report_year - 1
    else:
        year = report_year
    is_comparative = year < report_year or any(
        token in label for token in ("上年", "期初", "年初", "上期")
    )
    is_restated = restated
    if "balance_sheet" in statement_type:
        return None, date(year, 12, 31).isoformat(), "instant", is_comparative, is_restated
    return (
        date(year, 1, 1).isoformat(),
        date(year, 12, 31).isoformat(),
        "duration",
        is_comparative,
        is_restated,
    )


def extract_facts(
    *,
    filing_id: str,
    report_year: int,
    table: dict[str, Any],
    cells_by_position: dict[tuple[int, int], dict[str, Any]],
    period_labels: list[str] | None = None,
) -> list[dict[str, Any]]:
    statement_type = table.get("statement_type")
    statement_scope = table.get("statement_scope")
    matrix = table["_matrix"]
    if not statement_type or not statement_scope or not matrix:
        return []
    column_count = int(table["column_count"])
    labels = period_labels or column_labels(matrix, column_count)
    fact_rows: list[dict[str, Any]] = []

    for row_index, row in enumerate(matrix):
        row_values = [single_line(value) for value in row]
        if not any(row_values):
            continue
        label_column = next(
            (
                index
                for index, value in enumerate(row_values)
                if value and parse_decimal(value) is None and "项目" not in value
            ),
            None,
        )
        if label_column is None:
            continue
        raw_label = row_values[label_column]
        if len(raw_label) > 120 or raw_label in {"附注", "项目"}:
            continue
        concept_id = concept_for(raw_label)

        for column_index in range(label_column + 1, min(len(row_values), column_count)):
            raw_value = row_values[column_index]
            numeric_value = parse_decimal(raw_value)
            if numeric_value is None:
                continue
            period_label = labels[column_index]
            if "附注" in period_label:
                continue
            if (
                not period_label
                and column_count >= 4
                and column_index == label_column + 1
            ):
                continue
            if not period_label:
                value_rank = column_index - label_column
                if column_count >= 4:
                    value_rank -= 1
                if value_rank == 1:
                    period_label = (
                        f"{report_year}年12月31日"
                        if "balance_sheet" in statement_type
                        else f"{report_year}年度"
                    )
                elif value_rank == 2:
                    period_label = (
                        f"{report_year - 1}年12月31日"
                        if "balance_sheet" in statement_type
                        else f"{report_year - 1}年度"
                    )
            cell = cells_by_position.get((row_index, column_index))
            if not cell:
                continue
            period_start, period_end, period_type, comparative, restated = infer_period(
                period_label, report_year, statement_type
            )
            multiplier = table.get("unit_multiplier")
            normalized_value = (
                numeric_value * Decimal(str(multiplier))
                if multiplier is not None
                else None
            )
            fact_id = stable_id(
                filing_id,
                table["table_id"],
                row_index,
                column_index,
                prefix="fact_",
            )
            fact_rows.append(
                {
                    "fact_id": fact_id,
                    "filing_id": filing_id,
                    "table_id": table["table_id"],
                    "cell_id": cell["cell_id"],
                    "concept_id": concept_id,
                    "raw_label": raw_label,
                    "raw_value": raw_value,
                    "numeric_value": str(numeric_value),
                    "normalized_value": (
                        str(normalized_value) if normalized_value is not None else None
                    ),
                    "raw_unit": table.get("raw_unit"),
                    "normalized_unit": "CNY" if multiplier is not None else None,
                    "currency": "CNY" if multiplier is not None else None,
                    "period_start": period_start,
                    "period_end": period_end,
                    "period_type": period_type,
                    "statement_type": statement_type,
                    "statement_scope": statement_scope,
                    "period_label": period_label,
                    "is_comparative": comparative,
                    "is_restated": restated,
                    "supersedes_fact_id": None,
                    "version_status": "as_reported",
                    "difference_from_superseded": None,
                    "source_anchor": cell["source_anchor"],
                    "extraction_confidence": "0.9000" if concept_id else "0.7000",
                    "verification_status": "machine_extracted",
                }
            )
    return fact_rows


def link_fact_versions(facts: list[dict[str, Any]]) -> None:
    candidates: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for fact in facts:
        if not fact.get("concept_id") or not fact.get("normalized_value"):
            continue
        key = (
            fact["concept_id"],
            fact["period_end"],
            fact["statement_type"],
            fact["statement_scope"],
        )
        candidates.setdefault(key, []).append(fact)

    for versions in candidates.values():
        versions.sort(key=lambda item: item["filing_id"])
        previous = None
        for current in versions:
            if previous is not None:
                current["supersedes_fact_id"] = previous["fact_id"]
                difference = Decimal(current["normalized_value"]) - Decimal(
                    previous["normalized_value"]
                )
                current["difference_from_superseded"] = str(difference)
                current["version_status"] = (
                    "comparative_unchanged"
                    if difference == 0
                    else "comparative_changed"
                )
            previous = current
