from __future__ import annotations

import unittest
from decimal import Decimal

from annual_report_agent.financial import (
    classify_statement,
    column_labels,
    concept_for,
    detect_unit,
    infer_period,
)
from annual_report_agent.util import anchor, parse_decimal


class FinancialParsingTests(unittest.TestCase):
    def test_decimal_parsing(self) -> None:
        self.assertEqual(parse_decimal("1,234.50"), Decimal("1234.50"))
        self.assertEqual(parse_decimal("(1,234.50)"), Decimal("-1234.50"))
        self.assertIsNone(parse_decimal("—"))

    def test_statement_classification(self) -> None:
        self.assertEqual(
            classify_statement("宁德时代新能源科技股份有限公司 合并资产负债表"),
            ("consolidated_balance_sheet", "consolidated"),
        )
        self.assertEqual(
            classify_statement("合并资产负债表项目注释"),
            (None, None),
        )

    def test_unit(self) -> None:
        self.assertEqual(detect_unit("编制单位：宁德时代 单位：千元"), ("千元", Decimal("1000")))

    def test_concept_mapping(self) -> None:
        self.assertEqual(concept_for("资产总计"), "total_assets")
        self.assertEqual(
            concept_for("归属于上市公司股东的净利润"), "net_profit_parent"
        )
        self.assertIsNone(concept_for("流动负债合计"))
        self.assertIsNone(concept_for("归属于母公司所有者权益合计"))

    def test_column_labels_only_keep_period_headers(self) -> None:
        matrix = [
            ["项目", "2025年12月31日", "2024年12月31日"],
            ["货币资金", "100", "90"],
            ["资产总计", "200", "180"],
        ]
        self.assertEqual(
            column_labels(matrix, 3),
            ["", "2025年12月31日", "2024年12月31日"],
        )

    def test_period(self) -> None:
        self.assertEqual(
            infer_period("2023年12月31日", 2024, "consolidated_balance_sheet"),
            (None, "2023-12-31", "instant", True, False),
        )
        self.assertEqual(
            infer_period("2022 年1 月1 日", 2022, "consolidated_balance_sheet"),
            (None, "2021-12-31", "instant", True, False),
        )

    def test_anchor(self) -> None:
        self.assertEqual(
            anchor("DOC", 12, "table", "T1", "cell", "r2c3"),
            "annual-report://DOC/page/12/table/T1/cell/r2c3",
        )


if __name__ == "__main__":
    unittest.main()
