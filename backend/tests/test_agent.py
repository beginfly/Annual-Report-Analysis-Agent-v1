from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from backend.app.agent import (
    AnnualReportAgent,
    AnnualReportToolkit,
    DeepSeekModel,
)
from backend.app.main import create_app
from backend.app.models import AgentRequest
from backend.app.settings import Settings


def fact(
    fact_id: str,
    year: int,
    value: str,
    concept_id: str = "operating_revenue",
) -> dict[str, Any]:
    return {
        "fact_id": fact_id,
        "report_year": year,
        "concept_id": concept_id,
        "concept_label": "营业收入",
        "raw_label": "其中：营业收入",
        "raw_value": value,
        "normalized_value": value,
        "normalized_unit": "CNY",
        "statement_scope": "consolidated",
        "page_number": 10,
        "document_id": f"DOC-{year}",
        "source_anchor": f"annual-report://DOC-{year}/page/10/cell/r1c1",
        "pdf_url": f"/api/documents/DOC-{year}/pdf#page=10",
    }


class FakeData:
    def __init__(self):
        self.rows = [fact("F2024", 2024, "100"), fact("F2025", 2025, "125")]

    def health(self):
        return {"server_version": "test", "database": "memory", "size": "0"}

    def overview(self):
        return {
            "entity": {"name": "宁德时代"},
            "years": [2024, 2025],
            "counts": {"reports": 2},
            "quality": {"pass": 2},
            "concepts": [],
            "key_metrics": {"operating_revenue": self.rows},
        }

    def facts(self, **kwargs):
        years = kwargs.get("years") or []
        return [row for row in self.rows if not years or row["report_year"] in years]

    def evidence(self, fact_id):
        return next((row for row in self.rows if row["fact_id"] == fact_id), None)

    def table(self, table_id):
        return None

    def search(self, **kwargs):
        return []

    def document_path(self, document_id):
        return None


class RestatementData(FakeData):
    def search(self, **kwargs):
        return [
            {
                "report_year": 2024,
                "block_id": "B162",
                "block_type": "paragraph",
                "content": "执行解释第18号并进行追溯调整。",
                "source_anchor": "annual-report://DOC-2024/page/162/block/B162",
                "page_number": 162,
                "document_id": "DOC-2024",
                "pdf_url": "/api/documents/DOC-2024/pdf#page=162",
            }
        ]


class SequenceModel:
    model_name = "fake-thinking-model"

    def __init__(self):
        self.calls = 0

    def complete(self, messages, tools):
        self.calls += 1
        if self.calls == 1:
            return {
                "role": "assistant",
                "content": None,
                "reasoning_content": "先查询营业收入序列。",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "compare_metric",
                            "arguments": json.dumps(
                                {"concept_id": "operating_revenue"}
                            ),
                        },
                    }
                ],
            }
        return {
            "role": "assistant",
            "content": "营业收入由 100 增至 125，同比增长 25%。PDF 第 10 页。",
        }


class ReasoningReplayModel:
    model_name = "reasoning-required-model"

    def __init__(self):
        self.calls = 0
        self.reasoning_replayed = False

    def complete(self, messages, tools):
        self.calls += 1
        if self.calls == 1:
            return {
                "role": "assistant",
                "content": "",
                "reasoning_content": "需要先检索营业成本。",
                "tool_calls": [
                    {
                        "id": "search_1",
                        "type": "function",
                        "function": {
                            "name": "search_report_text",
                            "arguments": json.dumps(
                                {"query": "营业成本", "years": [2024]}
                            ),
                        },
                    }
                ],
            }
        assistant_messages = [
            message
            for message in messages
            if message.get("role") == "assistant"
        ]
        self.reasoning_replayed = (
            assistant_messages[-1].get("reasoning_content")
            == "需要先检索营业成本。"
        )
        if not self.reasoning_replayed:
            raise AssertionError("reasoning_content was not replayed")
        return {
            "role": "assistant",
            "content": "现有证据不足以判断重列原因。",
            "reasoning_content": "工具未返回相关原文。",
        }


class EndlessToolModel:
    model_name = "endless-tool-model"

    def __init__(self):
        self.calls = 0
        self.finalized_without_tools = False

    def complete(self, messages, tools):
        self.calls += 1
        if not tools:
            self.finalized_without_tools = True
            return {
                "role": "assistant",
                "content": "工具预算已结束，现有证据不足以判断。",
                "reasoning_content": "基于已有结果收敛回答。",
            }
        return {
            "role": "assistant",
            "content": "",
            "reasoning_content": f"第 {self.calls} 次继续检索。",
            "tool_calls": [
                {
                    "id": f"search_{self.calls}",
                    "type": "function",
                    "function": {
                        "name": "search_report_text",
                        "arguments": json.dumps(
                            {"query": "重列", "years": [2024]}
                        ),
                    },
                }
            ],
        }


class ToolkitTests(unittest.TestCase):
    def test_growth_series_uses_decimal_formula(self):
        toolkit = AnnualReportToolkit(FakeData())
        result = toolkit.execute(
            "compare_metric", {"concept_id": "operating_revenue"}
        )
        self.assertEqual(result["series"][1]["growth_rate_percent"], "25.0000")
        self.assertIn("125", result["series"][1]["growth_formula"])

    def test_calculation_is_evidence_linked(self):
        toolkit = AnnualReportToolkit(FakeData())
        result = toolkit.execute(
            "calculate",
            {
                "operation": "growth_rate",
                "left_fact_id": "F2025",
                "right_fact_id": "F2024",
            },
        )
        self.assertEqual(result["result"], "25.0000")
        self.assertEqual(result["left"]["source_anchor"].split("/")[2], "DOC-2025")

    def test_restatement_investigation_returns_deduplicated_evidence_bundle(self):
        toolkit = AnnualReportToolkit(RestatementData())
        result = toolkit.execute(
            "investigate_restatement",
            {
                "concept_id": "operating_cost",
                "report_year": 2024,
                "scope": "consolidated",
            },
        )
        self.assertEqual(result["concept_label"], "营业成本")
        self.assertEqual(result["evidence_count"], 1)
        self.assertEqual(result["evidence_matches"][0]["page_number"], 162)

    def test_agent_orchestrates_tool_and_returns_citations(self):
        agent = AnnualReportAgent(
            model=SequenceModel(),
            toolkit=AnnualReportToolkit(FakeData()),
        )
        response = agent.ask(AgentRequest(question="收入增长如何？"))
        self.assertIn("25%", response.answer)
        self.assertEqual(len(response.citations), 2)
        self.assertEqual(response.tool_trace[0].tool, "compare_metric")

    def test_agent_replays_reasoning_content_after_tool_call(self):
        model = ReasoningReplayModel()
        agent = AnnualReportAgent(
            model=model,
            toolkit=AnnualReportToolkit(FakeData()),
        )
        response = agent.ask(AgentRequest(question="营业成本为什么重列？"))
        self.assertTrue(model.reasoning_replayed)
        self.assertNotIn("需要先检索", response.answer)

    def test_agent_forces_final_answer_after_tool_budget(self):
        model = EndlessToolModel()
        agent = AnnualReportAgent(
            model=model,
            toolkit=AnnualReportToolkit(FakeData()),
            max_tool_rounds=2,
        )
        response = agent.ask(AgentRequest(question="营业成本为什么重列？"))
        self.assertTrue(model.finalized_without_tools)
        self.assertIn("证据不足", response.answer)
        self.assertEqual(len(response.tool_trace), 2)

    def test_deepseek_finalization_disables_thinking_and_tools(self):
        response = Mock()
        response.is_error = False
        response.json.return_value = {
            "choices": [{"message": {"role": "assistant", "content": "结论"}}]
        }
        with patch("backend.app.agent.httpx.Client") as client:
            client.return_value.__enter__.return_value.post.return_value = response
            model = DeepSeekModel(
                api_key="test",
                base_url="https://example.invalid",
                model="deepseek-v4-pro",
            )
            model.complete([{"role": "user", "content": "问题"}], [])
        payload = client.return_value.__enter__.return_value.post.call_args.kwargs[
            "json"
        ]
        self.assertEqual(payload["thinking"], {"type": "disabled"})
        self.assertNotIn("tools", payload)
        self.assertNotIn("tool_choice", payload)


class ApiTests(unittest.TestCase):
    def test_overview_and_agent_interfaces(self):
        settings = Settings(
            project_root=Path.cwd(),
            database_url="unused",
            deepseek_api_key=None,
            deepseek_base_url="https://example.invalid",
            deepseek_model="fake",
            cors_origins=("http://localhost:5173",),
        )
        app = create_app(
            settings=settings,
            data=FakeData(),
            model=SequenceModel(),
        )
        with TestClient(app) as client:
            overview = client.get("/api/overview")
            self.assertEqual(overview.status_code, 200)
            self.assertEqual(overview.json()["entity"]["name"], "宁德时代")
            answer = client.post(
                "/api/agent/chat",
                json={"question": "收入增长如何？", "history": []},
            )
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(len(answer.json()["citations"]), 2)


if __name__ == "__main__":
    unittest.main()
