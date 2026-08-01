from __future__ import annotations

import json
from decimal import Decimal, DivisionByZero
from typing import Any, Protocol

import httpx

from .catalog import CONCEPTS
from .data import AnnualReportData
from .models import AgentRequest, AgentResponse, Citation, ToolTrace


SYSTEM_PROMPT = """
你是宁德时代 A 股年报分析 Agent。你的目标不是猜测，而是给出可复核的财务分析。

必须遵守：
1. 涉及公司数字、期间、同比、口径或原文结论时，先调用工具。
2. 优先使用合并口径、当期、报告年末事实；若使用母公司、比较期或重列值，必须明确说明。
3. 不自行心算财务比率；使用 calculate 工具并在答案中写出公式、分子、分母和结果。
4. 只基于工具返回的数据下结论。证据不足时明确说“不足以判断”。
5. 回答使用简洁中文；数字注明单位，结论后用“PDF 第 N 页”指出证据位置。
6. 不输出隐藏思维过程。可以给出简短的计算步骤和证据说明。
7. 不把机器提取结果描述成审计意见，不提供确定性的买卖建议。
8. 遇到“重列、重述、追溯调整、口径变化”问题，优先调用 investigate_restatement；
   该工具返回事实与原文包后应直接回答，不要继续穷举近义检索。
9. 严格区分原文、计算和推断。原文未写明旧列报科目时，不得推断为“销售费用”；
   “未产生重大影响”不得改写成“没有影响”或“不影响净利润”。
""".strip()


class ModelClient(Protocol):
    model_name: str

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]: ...


class ModelNotConfigured(RuntimeError):
    pass


class DeepSeekModel:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout_seconds: float = 90,
    ):
        self.model_name = model
        self._api_key = api_key
        self._url = f"{base_url.rstrip('/')}/chat/completions"
        self._timeout = timeout_seconds

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        payload = {
            "model": self.model_name,
            "messages": messages,
            "max_tokens": 4096,
            "thinking": {"type": "enabled" if tools else "disabled"},
        }
        if tools:
            payload["tools"] = tools
        with httpx.Client(timeout=self._timeout) as client:
            response = client.post(
                self._url,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        if response.is_error:
            try:
                detail = response.json().get("error", {}).get("message")
            except (ValueError, AttributeError):
                detail = None
            raise RuntimeError(
                f"DeepSeek request failed ({response.status_code}): "
                f"{detail or 'unknown error'}"
            )
        body = response.json()
        choices = body.get("choices") or []
        if not choices:
            raise RuntimeError("DeepSeek returned no choices")
        return choices[0]["message"]


class MissingModel:
    model_name = "not-configured"

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        raise ModelNotConfigured(
            "DEEPSEEK_API_KEY is not configured on the FastAPI backend"
        )


class AnnualReportToolkit:
    """Deep tool module: validated arguments, SQL selection and calculations."""

    def __init__(self, data: AnnualReportData):
        self._data = data

    @property
    def schemas(self) -> list[dict[str, Any]]:
        concept_ids = sorted(CONCEPTS)
        return [
            {
                "type": "function",
                "function": {
                    "name": "get_financial_facts",
                    "description": (
                        "查询结构化财务事实。默认只取合并口径、当期事实，"
                        "返回原始值、标准化值、期间和 PDF 来源。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "concept_ids": {
                                "type": "array",
                                "items": {"type": "string", "enum": concept_ids},
                                "minItems": 1,
                            },
                            "years": {
                                "type": "array",
                                "items": {
                                    "type": "integer",
                                    "minimum": 2021,
                                    "maximum": 2025,
                                },
                            },
                            "scope": {
                                "type": "string",
                                "enum": ["consolidated", "parent"],
                                "default": "consolidated",
                            },
                            "include_comparative": {
                                "type": "boolean",
                                "default": False,
                            },
                        },
                        "required": ["concept_ids"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "compare_metric",
                    "description": (
                        "取得一个财务指标的跨年当期序列，并用精确 Decimal "
                        "计算相邻年度同比。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "concept_id": {
                                "type": "string",
                                "enum": concept_ids,
                            },
                            "years": {
                                "type": "array",
                                "items": {
                                    "type": "integer",
                                    "minimum": 2021,
                                    "maximum": 2025,
                                },
                            },
                            "scope": {
                                "type": "string",
                                "enum": ["consolidated", "parent"],
                                "default": "consolidated",
                            },
                        },
                        "required": ["concept_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "investigate_restatement",
                    "description": (
                        "调查财务指标为何重列、重述、追溯调整或改变列报口径。"
                        "一次返回新旧财务事实及会计政策原文证据包；取得结果后"
                        "通常应直接回答，不再穷举搜索。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "concept_id": {
                                "type": "string",
                                "enum": concept_ids,
                            },
                            "report_year": {
                                "type": "integer",
                                "minimum": 2021,
                                "maximum": 2025,
                            },
                            "scope": {
                                "type": "string",
                                "enum": ["consolidated", "parent"],
                                "default": "consolidated",
                            },
                        },
                        "required": ["concept_id", "report_year"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_fact_evidence",
                    "description": (
                        "按 fact_id 获取原始标签、单位、PDF 页码、表格、"
                        "单元格 bbox 与来源锚点。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {"fact_id": {"type": "string"}},
                        "required": ["fact_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_report_text",
                    "description": (
                        "使用中文 BM25、精确短语和本地向量混合检索年报正文，"
                        "经去重重排后返回最相关段落与 PDF 页码。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "minLength": 1},
                            "years": {
                                "type": "array",
                                "items": {
                                    "type": "integer",
                                    "minimum": 2021,
                                    "maximum": 2025,
                                },
                            },
                            "limit": {
                                "type": "integer",
                                "minimum": 5,
                                "maximum": 10,
                                "default": 8,
                            },
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "calculate",
                    "description": (
                        "使用两个 fact_id 做可复核计算。growth_rate=(left-right)"
                        "/abs(right)*100；ratio=left/right*100；difference=left-right。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "operation": {
                                "type": "string",
                                "enum": ["difference", "ratio", "growth_rate"],
                            },
                            "left_fact_id": {"type": "string"},
                            "right_fact_id": {"type": "string"},
                        },
                        "required": [
                            "operation",
                            "left_fact_id",
                            "right_fact_id",
                        ],
                    },
                },
            },
        ]

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "get_financial_facts":
            concept_ids = list(arguments.get("concept_ids") or [])
            years = _valid_years(arguments.get("years") or [])
            scope = _valid_scope(arguments.get("scope", "consolidated"))
            facts = self._data.facts(
                concept_ids=concept_ids,
                years=years,
                scope=scope,
                current_only=not bool(arguments.get("include_comparative", False)),
                limit=100,
            )
            return {"facts": facts, "count": len(facts)}
        if name == "compare_metric":
            concept_id = str(arguments["concept_id"])
            years = _valid_years(arguments.get("years") or [])
            scope = _valid_scope(arguments.get("scope", "consolidated"))
            facts = self._data.facts(
                concept_ids=[concept_id],
                years=years,
                scope=scope,
                current_only=True,
                limit=20,
            )
            return {
                "concept_id": concept_id,
                "series": _with_growth(facts),
                "count": len(facts),
            }
        if name == "investigate_restatement":
            concept_id = str(arguments["concept_id"])
            if concept_id not in CONCEPTS:
                raise ValueError("Unknown concept_id")
            report_year = int(arguments["report_year"])
            _valid_years([report_year])
            scope = _valid_scope(arguments.get("scope", "consolidated"))
            years = [year for year in (report_year - 1, report_year) if year >= 2021]
            facts = self._data.facts(
                concept_ids=[concept_id],
                years=years,
                scope=scope,
                current_only=False,
                limit=50,
            )
            cause_terms = [
                "追溯调整",
                "重述",
                "解释第18号",
                "会计政策变更",
            ]
            cause_matches: dict[str, dict[str, Any]] = {}
            for query in cause_terms:
                for row in self._data.search(
                    query=query,
                    years=[report_year],
                    limit=10,
                ):
                    cause_matches[str(row["source_anchor"])] = row
            concept_matches = {
                str(row["source_anchor"]): row
                for row in self._data.search(
                    query=CONCEPTS[concept_id]["label"],
                    years=[report_year],
                    limit=10,
                )
            }
            cause_pages = {
                int(row["page_number"]) for row in cause_matches.values()
            }
            concept_pages = {
                int(row["page_number"]) for row in concept_matches.values()
            }
            intersecting_pages = cause_pages & concept_pages
            if intersecting_pages:
                focused_pages = {
                    page + offset
                    for page in intersecting_pages
                    for offset in (-1, 0, 1)
                }
                evidence_matches = [
                    row
                    for row in {
                        **cause_matches,
                        **concept_matches,
                    }.values()
                    if int(row["page_number"]) in focused_pages
                ]
            else:
                evidence_matches = list(cause_matches.values()) + list(
                    concept_matches.values()
                )[:5]
            return {
                "concept_id": concept_id,
                "concept_label": CONCEPTS[concept_id]["label"],
                "report_year": report_year,
                "facts": facts,
                "evidence_matches": evidence_matches,
                "fact_count": len(facts),
                "evidence_count": len(evidence_matches),
                "instruction": (
                    "请根据这些事实和原文直接回答；若仍不足，明确说明不足。"
                    "只有原文明确出现旧列报科目时才能说明从何科目转入，"
                    "否则只说明新准则要求及追溯调整事实。不得把“未产生"
                    "重大影响”改写成“没有影响”或“不影响净利润”。"
                ),
            }
        if name == "get_fact_evidence":
            evidence = self._data.evidence(str(arguments["fact_id"]))
            if not evidence:
                raise ValueError("Unknown fact_id")
            return {"evidence": evidence}
        if name == "search_report_text":
            query = str(arguments["query"]).strip()
            if not query:
                raise ValueError("Search query cannot be empty")
            rows = self._data.search(
                query=query,
                years=_valid_years(arguments.get("years") or []),
                limit=min(10, max(5, int(arguments.get("limit", 8)))),
            )
            return {"matches": rows, "count": len(rows)}
        if name == "calculate":
            return self._calculate(
                operation=str(arguments["operation"]),
                left_fact_id=str(arguments["left_fact_id"]),
                right_fact_id=str(arguments["right_fact_id"]),
            )
        raise ValueError(f"Unknown tool: {name}")

    def _calculate(
        self,
        *,
        operation: str,
        left_fact_id: str,
        right_fact_id: str,
    ) -> dict[str, Any]:
        left = self._data.evidence(left_fact_id)
        right = self._data.evidence(right_fact_id)
        if not left or not right:
            raise ValueError("Both fact ids must exist")
        if left["normalized_unit"] != right["normalized_unit"]:
            raise ValueError("Facts must use the same normalized unit")
        left_value = Decimal(left["normalized_value"])
        right_value = Decimal(right["normalized_value"])
        try:
            if operation == "difference":
                result = left_value - right_value
                formula = "left - right"
                unit = left["normalized_unit"]
            elif operation == "ratio":
                result = left_value / right_value * Decimal("100")
                formula = "left / right × 100"
                unit = "%"
            elif operation == "growth_rate":
                result = (
                    (left_value - right_value)
                    / abs(right_value)
                    * Decimal("100")
                )
                formula = "(left - right) / abs(right) × 100"
                unit = "%"
            else:
                raise ValueError(f"Unsupported operation: {operation}")
        except DivisionByZero as exc:
            raise ValueError("Cannot divide by zero") from exc
        return {
            "operation": operation,
            "formula": formula,
            "left": left,
            "right": right,
            "result": str(result.quantize(Decimal("0.0001"))),
            "unit": unit,
        }


class AnnualReportAgent:
    """One small interface over model orchestration, tools and citations."""

    def __init__(
        self,
        *,
        model: ModelClient,
        toolkit: AnnualReportToolkit,
        max_tool_rounds: int = 6,
    ):
        self._model = model
        self._toolkit = toolkit
        self._max_tool_rounds = max_tool_rounds

    def ask(self, request: AgentRequest) -> AgentResponse:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT}
        ]
        messages.extend(message.model_dump() for message in request.history)
        messages.append({"role": "user", "content": request.question})
        citations: dict[str, Citation] = {}
        trace: list[ToolTrace] = []

        for _ in range(self._max_tool_rounds):
            assistant = self._model.complete(messages, self._toolkit.schemas)
            tool_calls = assistant.get("tool_calls") or []
            if not tool_calls:
                answer = (assistant.get("content") or "").strip()
                if not answer:
                    raise RuntimeError("Model returned an empty answer")
                return AgentResponse(
                    answer=answer,
                    citations=list(citations.values()),
                    tool_trace=trace,
                    model=self._model.model_name,
                )
            assistant_message = {
                "role": "assistant",
                "content": assistant.get("content") or "",
                "tool_calls": tool_calls,
            }
            if "reasoning_content" in assistant:
                assistant_message["reasoning_content"] = assistant.get(
                    "reasoning_content"
                )
            messages.append(assistant_message)
            for call in tool_calls:
                name = call["function"]["name"]
                try:
                    arguments = json.loads(call["function"].get("arguments") or "{}")
                    result = self._toolkit.execute(name, arguments)
                    _collect_citations(result, citations)
                    summary = _tool_summary(name, result)
                    content = json.dumps(result, ensure_ascii=False)
                except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                    summary = f"参数或执行错误：{exc}"
                    content = json.dumps(
                        {"error": str(exc)}, ensure_ascii=False
                    )
                trace.append(ToolTrace(tool=name, summary=summary))
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": content,
                    }
                )
        messages.append(
            {
                "role": "user",
                "content": (
                    "工具调用阶段已结束。请只基于上面的工具结果直接给出"
                    "最终中文答案；证据不足就明确说明。不要输出工具调用、"
                    "XML、DSML 或内部协议。"
                ),
            }
        )
        final_assistant = self._model.complete(messages, [])
        answer = (final_assistant.get("content") or "").strip()
        if not answer or any(
            marker in answer
            for marker in ("DSML", "tool_calls", "<｜｜", "<invoke")
        ):
            raise RuntimeError(
                "Model returned an invalid final answer after using its tools"
            )
        return AgentResponse(
            answer=answer,
            citations=list(citations.values()),
            tool_trace=trace,
            model=self._model.model_name,
        )


def _valid_years(values: list[Any]) -> list[int]:
    years = sorted({int(value) for value in values})
    if any(year < 2021 or year > 2025 for year in years):
        raise ValueError("Years must be between 2021 and 2025")
    return years


def _valid_scope(value: Any) -> str:
    scope = str(value)
    if scope not in {"consolidated", "parent"}:
        raise ValueError("Scope must be consolidated or parent")
    return scope


def _with_growth(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(facts, key=lambda fact: fact["report_year"])
    previous: Decimal | None = None
    output = []
    for fact in ordered:
        current = Decimal(fact["normalized_value"])
        growth = None
        formula = None
        if previous is not None and previous != 0:
            growth = (
                (current - previous) / abs(previous) * Decimal("100")
            ).quantize(Decimal("0.0001"))
            formula = f"({current} - {previous}) / abs({previous}) × 100"
        output.append(
            {
                **fact,
                "growth_rate_percent": str(growth) if growth is not None else None,
                "growth_formula": formula,
            }
        )
        previous = current
    return output


def _collect_citations(value: Any, citations: dict[str, Citation]) -> None:
    if isinstance(value, dict):
        if (
            value.get("source_anchor")
            and value.get("report_year")
            and value.get("page_number")
        ):
            anchor = str(value["source_anchor"])
            citations[anchor] = Citation(
                fact_id=value.get("fact_id"),
                label=str(
                    value.get("concept_label")
                    or value.get("raw_label")
                    or value.get("block_type")
                    or "年报原文"
                ),
                value=(
                    str(value.get("normalized_value"))
                    if value.get("normalized_value") is not None
                    else None
                ),
                unit=value.get("normalized_unit"),
                report_year=int(value["report_year"]),
                page_number=int(value["page_number"]),
                source_anchor=anchor,
                pdf_url=str(value.get("pdf_url") or ""),
            )
        for item in value.values():
            _collect_citations(item, citations)
    elif isinstance(value, list):
        for item in value:
            _collect_citations(item, citations)


def _tool_summary(name: str, result: dict[str, Any]) -> str:
    if name == "investigate_restatement":
        return (
            f"返回 {result['fact_count']} 条事实和 "
            f"{result['evidence_count']} 条原文证据"
        )
    if name == "search_report_text":
        matches = result.get("matches") or []
        reranked_count = sum(
            1 for match in matches if match.get("reranker_applied")
        )
        if reranked_count:
            return (
                f"返回 {result['count']} 条原文，"
                f"本地 Cross-Encoder 已重排 {reranked_count} 条结果"
            )
        return (
            f"返回 {result['count']} 条原文，"
            "Reranker 不可用，已使用可解释融合降级"
        )
    if "count" in result:
        return f"返回 {result['count']} 条记录"
    if name == "calculate":
        return (
            f"{result['formula']} = {result['result']} {result['unit'] or ''}"
        ).strip()
    if name == "get_fact_evidence":
        evidence = result["evidence"]
        return f"定位到 PDF 第 {evidence['page_number']} 页"
    return "执行完成"
