from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.app.retrieval import HybridRetriever, SearchDocument


DOCUMENTS = [
    {
        "block_id": "block_1",
        "report_year": 2024,
        "block_type": "paragraph",
        "content": "公司营业收入下降主要由于锂电池产品价格下降。",
        "source_anchor": "annual-report://doc-2024/page/10/block/block_1",
        "page_number": 10,
        "document_id": "doc-2024",
    },
    {
        "block_id": "block_2",
        "report_year": 2025,
        "block_type": "paragraph",
        "content": "海外市场需求增长推动动力电池销量提升。",
        "source_anchor": "annual-report://doc-2025/page/20/block/block_2",
        "page_number": 20,
        "document_id": "doc-2025",
    },
    {
        "block_id": "block_3",
        "report_year": 2025,
        "block_type": "paragraph",
        "content": "公司执行企业会计准则解释第18号，并对比较期间进行追溯调整。",
        "source_anchor": "annual-report://doc-2025/page/30/block/block_3",
        "page_number": 30,
        "document_id": "doc-2025",
    },
    {
        "block_id": "block_4",
        "report_year": 2025,
        "block_type": "paragraph",
        "content": "本集团持续加强公司治理和内部控制建设。",
        "source_anchor": "annual-report://doc-2025/page/40/block/block_4",
        "page_number": 40,
        "document_id": "doc-2025",
    },
    {
        "block_id": "block_5",
        "report_year": 2024,
        "block_type": "paragraph",
        "content": "研发投入用于新型电池材料与生产工艺开发。",
        "source_anchor": "annual-report://doc-2024/page/50/block/block_5",
        "page_number": 50,
        "document_id": "doc-2024",
    },
]


class FakeDenseRetriever:
    def __init__(self, scores_by_query: dict[str, dict[str, float]]):
        self.scores_by_query = scores_by_query

    def search(
        self,
        *,
        query: str,
        documents: list[SearchDocument],
        allowed_indices: set[int],
        top_k: int,
    ) -> dict[int, float]:
        configured = self.scores_by_query.get(query, {})
        scores = {
            index: configured[document.block_id]
            for index, document in enumerate(documents)
            if index in allowed_indices and document.block_id in configured
        }
        return dict(
            sorted(scores.items(), key=lambda item: -item[1])[:top_k]
        )

    def status(self) -> dict[str, Any]:
        return {"ready": True, "model_name": "fake"}


class FakeReranker:
    def __init__(self, scores_by_query: dict[str, dict[str, float]]):
        self.scores_by_query = scores_by_query

    def rerank(
        self,
        *,
        query: str,
        documents: list[SearchDocument],
        candidate_indices: list[int],
    ) -> dict[int, float]:
        configured = self.scores_by_query.get(query)
        if configured is None:
            return {
                document_index: float(len(candidate_indices) - position)
                for position, document_index in enumerate(candidate_indices)
            }
        return {
            document_index: configured[documents[document_index].block_id]
            for document_index in candidate_indices
            if documents[document_index].block_id in configured
        }

    def status(self) -> dict[str, Any]:
        return {
            "strategy": "fake_cross_encoder",
            "loaded": True,
            "model_name": "fake",
            "error": None,
        }


class FailingReranker:
    def rerank(
        self,
        *,
        query: str,
        documents: list[SearchDocument],
        candidate_indices: list[int],
    ) -> dict[int, float]:
        raise RuntimeError("reranker unavailable")

    def status(self) -> dict[str, Any]:
        return {
            "strategy": "fake_cross_encoder",
            "loaded": False,
            "model_name": "fake",
            "error": "reranker unavailable",
        }


def retriever(
    scores_by_query: dict[str, dict[str, float]],
    *,
    reranker: FakeReranker | FailingReranker | None = None,
) -> HybridRetriever:
    return HybridRetriever(
        corpus_loader=lambda: DOCUMENTS,
        index_dir=Path("unused"),
        model_cache_dir=Path("unused"),
        dense_retriever=FakeDenseRetriever(scores_by_query),
        reranker=reranker or FakeReranker({}),
    )


def test_bm25_and_phrase_find_unspaced_chinese_question() -> None:
    results = retriever({}).search(
        query="营业收入下降原因",
        years=[],
        limit=5,
    )

    assert results[0]["block_id"] == "block_1"
    assert "bm25" in results[0]["retrieval_channels"]
    assert "phrase" in results[0]["retrieval_channels"]
    assert results[0]["retrieval_rank"] == 1


def test_dense_semantics_enters_candidates_and_results_are_deduplicated() -> None:
    results = retriever(
        {"会计政策改变影响": {"block_3": 0.91, "block_4": 0.25}}
    ).search(
        query="会计政策改变影响",
        years=[2025],
        limit=8,
    )

    block_ids = [result["block_id"] for result in results]
    assert block_ids[0] == "block_3"
    assert len(block_ids) == len(set(block_ids))
    assert "vector" in results[0]["retrieval_channels"]
    assert all(result["report_year"] == 2025 for result in results)
    assert len(results) <= 10


def test_candidate_present_in_multiple_channels_gets_fusion_boost() -> None:
    results = retriever(
        {
            "营业收入下降": {
                "block_1": 0.88,
                "block_2": 0.95,
            }
        }
    ).search(
        query="营业收入下降",
        years=[],
        limit=5,
    )

    assert results[0]["block_id"] == "block_1"
    assert set(results[0]["retrieval_channels"]) == {
        "bm25",
        "phrase",
        "vector",
    }


def test_cross_encoder_reranks_fused_candidates_and_keeps_explanation() -> None:
    query = "revenue decline"
    results = retriever(
        {
            query: {
                "block_1": 0.95,
                "block_2": 0.90,
            }
        },
        reranker=FakeReranker(
            {
                query: {
                    "block_1": -0.25,
                    "block_2": 0.98,
                }
            }
        ),
    ).search(
        query=query,
        years=[],
        limit=5,
    )

    assert results[0]["block_id"] == "block_2"
    assert results[0]["reranker_applied"] is True
    assert results[0]["reranker_rank"] == 1
    assert results[0]["reranker_score"] == 0.98
    assert results[0]["fusion_rank"] == 2
    assert results[0]["fusion_score"] == results[0]["retrieval_rank_score"]
    assert results[0]["final_rank_score"] > 0
    assert results[0]["ranking_stage"] == "fusion_cross_encoder_blend"


def test_reranker_failure_falls_back_to_explainable_fusion() -> None:
    query = "revenue decline"
    search = retriever(
        {
            query: {
                "block_1": 0.95,
                "block_2": 0.90,
            }
        },
        reranker=FailingReranker(),
    )

    results = search.search(query=query, years=[], limit=5)

    assert results[0]["block_id"] == "block_1"
    assert results[0]["reranker_applied"] is False
    assert results[0]["reranker_score"] is None
    assert results[0]["ranking_stage"] == "rank_fusion_fallback"
    assert search.status()["last_reranker_error"] == "reranker unavailable"
