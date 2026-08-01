from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatHistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=20_000)


class AgentRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4_000)
    history: list[ChatHistoryMessage] = Field(default_factory=list, max_length=12)


class Citation(BaseModel):
    fact_id: str | None = None
    label: str
    value: str | None = None
    unit: str | None = None
    report_year: int
    page_number: int
    source_anchor: str
    pdf_url: str


class ToolTrace(BaseModel):
    tool: str
    summary: str


class AgentResponse(BaseModel):
    answer: str
    citations: list[Citation]
    tool_trace: list[ToolTrace]
    model: str


class FactQuery(BaseModel):
    concept_ids: list[str] = Field(default_factory=list, max_length=20)
    years: list[int] = Field(default_factory=list, max_length=10)
    scope: Literal["consolidated", "parent"] = "consolidated"
    current_only: bool = True
    limit: int = Field(default=100, ge=1, le=500)


class CalculationRequest(BaseModel):
    operation: Literal["difference", "ratio", "growth_rate"]
    left_fact_id: str
    right_fact_id: str


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=100)
    years: list[int] = Field(default_factory=list, max_length=10)
    limit: int = Field(default=10, ge=1, le=30)


JsonObject = dict[str, Any]
