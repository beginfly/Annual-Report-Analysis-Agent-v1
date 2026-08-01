from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .agent import (
    AnnualReportAgent,
    AnnualReportToolkit,
    DeepSeekModel,
    MissingModel,
    ModelClient,
    ModelNotConfigured,
)
from .data import AnnualReportData, PostgresAnnualReportData
from .models import (
    AgentRequest,
    AgentResponse,
    CalculationRequest,
)
from .settings import Settings


logger = logging.getLogger(__name__)


def create_app(
    *,
    settings: Settings | None = None,
    data: AnnualReportData | None = None,
    model: ModelClient | None = None,
) -> FastAPI:
    app_settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        data_module = data or PostgresAnnualReportData(
            app_settings.database_url,
            app_settings.project_root,
            embedding_model=app_settings.embedding_model,
            reranker_model=app_settings.reranker_model,
            rerank_candidate_k=app_settings.rerank_candidate_k,
            search_index_dir=app_settings.search_index_dir,
            embedding_cache_dir=app_settings.embedding_cache_dir,
        )
        if model is not None:
            model_module = model
        elif app_settings.deepseek_api_key:
            model_module = DeepSeekModel(
                api_key=app_settings.deepseek_api_key,
                base_url=app_settings.deepseek_base_url,
                model=app_settings.deepseek_model,
            )
        else:
            model_module = MissingModel()
        toolkit = AnnualReportToolkit(data_module)
        application.state.data = data_module
        application.state.toolkit = toolkit
        application.state.agent = AnnualReportAgent(
            model=model_module,
            toolkit=toolkit,
        )
        application.state.model = model_module
        yield

    application = FastAPI(
        title="Annual Report Analysis Agent",
        version="0.2.0",
        description=(
            "Evidence-linked CATL annual-report facts, calculations and Agent tools."
        ),
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(app_settings.cors_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    @application.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        try:
            database = request.app.state.data.health()
            database_status = "connected"
        except Exception as exc:
            database = {"error": str(exc)}
            database_status = "error"
        model_module = request.app.state.model
        return {
            "status": (
                "ok" if database_status == "connected" else "degraded"
            ),
            "database_status": database_status,
            "database": database,
            "model": model_module.model_name,
            "model_configured": not isinstance(model_module, MissingModel),
        }

    @application.get("/api/overview")
    def overview(request: Request) -> dict[str, Any]:
        return request.app.state.data.overview()

    @application.get("/api/facts")
    def facts(
        request: Request,
        concept_id: list[str] = Query(default=[]),
        year: list[int] = Query(default=[]),
        scope: str = Query(default="consolidated"),
        current_only: bool = Query(default=True),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        try:
            rows = request.app.state.data.facts(
                concept_ids=concept_id,
                years=year,
                scope=scope,
                current_only=current_only,
                limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"facts": rows, "count": len(rows)}

    @application.get("/api/metrics/{concept_id}")
    def metric_series(
        concept_id: str,
        request: Request,
        year: list[int] = Query(default=[]),
        scope: str = Query(default="consolidated"),
    ) -> dict[str, Any]:
        try:
            return request.app.state.toolkit.execute(
                "compare_metric",
                {"concept_id": concept_id, "years": year, "scope": scope},
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.get("/api/facts/{fact_id}/evidence")
    def fact_evidence(fact_id: str, request: Request) -> dict[str, Any]:
        evidence = request.app.state.data.evidence(fact_id)
        if not evidence:
            raise HTTPException(status_code=404, detail="Fact not found")
        return evidence

    @application.get("/api/tables/{table_id}")
    def table(table_id: str, request: Request) -> dict[str, Any]:
        result = request.app.state.data.table(table_id)
        if not result:
            raise HTTPException(status_code=404, detail="Table not found")
        return result

    @application.get("/api/search")
    def search(
        request: Request,
        q: str = Query(min_length=1, max_length=100),
        year: list[int] = Query(default=[]),
        limit: int = Query(default=8, ge=5, le=10),
    ) -> dict[str, Any]:
        rows = request.app.state.data.search(
            query=q, years=year, limit=limit
        )
        return {
            "matches": rows,
            "count": len(rows),
            "strategy": (
                rows[0]["retrieval_strategy"]
                if rows
                else (
                    "bm25+exact_phrase+dense_vector"
                    "+rank_fusion+cross_encoder_rerank"
                )
            ),
        }

    @application.post("/api/calculate")
    def calculate(
        payload: CalculationRequest, request: Request
    ) -> dict[str, Any]:
        try:
            return request.app.state.toolkit.execute(
                "calculate", payload.model_dump()
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.post("/api/agent/chat", response_model=AgentResponse)
    def agent_chat(
        payload: AgentRequest, request: Request
    ) -> AgentResponse:
        try:
            return request.app.state.agent.ask(payload)
        except ModelNotConfigured as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except RuntimeError as exc:
            logger.exception("Annual-report Agent request failed")
            raise HTTPException(
                status_code=502,
                detail=(
                    "模型暂时无法完成本次分析，请稍后重试或缩小问题范围。"
                ),
            ) from exc

    @application.get("/api/documents/{document_id}/pdf")
    def document_pdf(document_id: str, request: Request) -> FileResponse:
        path = request.app.state.data.document_path(document_id)
        if not path:
            raise HTTPException(status_code=404, detail="Document not found")
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=path.name,
            content_disposition_type="inline",
        )

    return application


app = create_app()
