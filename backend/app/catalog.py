from __future__ import annotations


CONCEPTS = {
    "total_assets": {"label": "资产总计", "statement": "balance"},
    "total_liabilities": {"label": "负债合计", "statement": "balance"},
    "total_equity": {"label": "所有者权益合计", "statement": "balance"},
    "liabilities_and_equity": {
        "label": "负债和所有者权益总计",
        "statement": "balance",
    },
    "operating_revenue": {"label": "营业收入", "statement": "income"},
    "total_operating_revenue": {"label": "营业总收入", "statement": "income"},
    "operating_cost": {"label": "营业成本", "statement": "income"},
    "operating_profit": {"label": "营业利润", "statement": "income"},
    "profit_before_tax": {"label": "利润总额", "statement": "income"},
    "net_profit": {"label": "净利润", "statement": "income"},
    "net_profit_parent": {
        "label": "归母净利润",
        "statement": "income",
    },
    "net_cash_operating": {
        "label": "经营活动现金流量净额",
        "statement": "cash_flow",
    },
    "net_cash_investing": {
        "label": "投资活动现金流量净额",
        "statement": "cash_flow",
    },
    "net_cash_financing": {
        "label": "筹资活动现金流量净额",
        "statement": "cash_flow",
    },
    "net_increase_cash": {
        "label": "现金及现金等价物净增加额",
        "statement": "cash_flow",
    },
    "ending_cash": {
        "label": "期末现金及现金等价物余额",
        "statement": "cash_flow",
    },
}

CORE_CONCEPTS = (
    "operating_revenue",
    "net_profit_parent",
    "net_cash_operating",
    "total_assets",
    "total_liabilities",
    "total_equity",
)


def concept_payload() -> list[dict[str, str]]:
    return [
        {"id": concept_id, **metadata}
        for concept_id, metadata in CONCEPTS.items()
    ]
