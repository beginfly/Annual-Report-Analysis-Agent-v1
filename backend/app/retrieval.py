from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
import logging
import math
from pathlib import Path
import re
from threading import Lock
from typing import Any, Callable, Iterable, Protocol

import jieba
import numpy as np


DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-zh-v1.5"
DEFAULT_RERANKER_MODEL = "BAAI/bge-reranker-base"
DEFAULT_RECALL_K = 30
DEFAULT_RERANK_CANDIDATE_K = 24
RERANK_FINAL_WEIGHT = 0.55
FUSION_FINAL_WEIGHT = 0.45
MIN_FINAL_K = 5
MAX_FINAL_K = 10

_QUESTION_WORDS = {
    "什么",
    "为什么",
    "如何",
    "怎么",
    "是否",
    "哪些",
    "多少",
    "情况",
    "原因",
    "分析",
    "说明",
    "请问",
    "请",
    "一下",
    "年报",
    "公司",
}
_DOMAIN_TERMS = {
    "资产总计",
    "负债合计",
    "所有者权益合计",
    "资产负债率",
    "营业收入",
    "营业成本",
    "营业利润",
    "利润总额",
    "归母净利润",
    "经营活动现金流量净额",
    "投资活动现金流量净额",
    "筹资活动现金流量净额",
    "现金及现金等价物",
    "会计政策变更",
    "追溯调整",
    "比较期间",
    "解释第18号",
    "合并资产负债表",
    "合并利润表",
    "合并现金流量表",
}
_QUOTED_RE = re.compile(r"[“\"]([^”\"]{2,50})[”\"]")
_SEPARATOR_RE = re.compile(r"[\s,，、;；:：。！？!?（）()\[\]【】《》<>]+")
_TOKEN_RE = re.compile(r"^[\u3400-\u9fffA-Za-z0-9._%+-]+$")

jieba.setLogLevel(logging.WARNING)
for _term in _DOMAIN_TERMS:
    jieba.add_word(_term, freq=2_000_000)


@dataclass(frozen=True)
class SearchDocument:
    chunk_id: str
    block_id: str
    report_year: int
    block_type: str
    content: str
    source_anchor: str
    page_number: int
    document_id: str
    context_source_anchors: tuple[str, ...]

    @classmethod
    def from_mapping(cls, value: dict[str, Any]) -> "SearchDocument":
        return cls(
            chunk_id=str(value.get("chunk_id") or value["block_id"]),
            block_id=str(value["block_id"]),
            report_year=int(value["report_year"]),
            block_type=str(value["block_type"]),
            content=str(value["content"]),
            source_anchor=str(value["source_anchor"]),
            page_number=int(value["page_number"]),
            document_id=str(value["document_id"]),
            context_source_anchors=tuple(
                str(anchor)
                for anchor in value.get(
                    "context_source_anchors",
                    [value["source_anchor"]],
                )
            ),
        )

    def payload(self) -> dict[str, Any]:
        return {
            "report_year": self.report_year,
            "block_id": self.block_id,
            "chunk_id": self.chunk_id,
            "block_type": self.block_type,
            "content": self.content,
            "source_anchor": self.source_anchor,
            "page_number": self.page_number,
            "document_id": self.document_id,
            "context_source_anchors": list(self.context_source_anchors),
            "pdf_url": (
                f"/api/documents/{self.document_id}/pdf"
                f"#page={self.page_number}"
            ),
        }


class DenseRetriever(Protocol):
    def search(
        self,
        *,
        query: str,
        documents: list[SearchDocument],
        allowed_indices: set[int],
        top_k: int,
    ) -> dict[int, float]: ...

    def status(self) -> dict[str, Any]: ...


class Reranker(Protocol):
    def rerank(
        self,
        *,
        query: str,
        documents: list[SearchDocument],
        candidate_indices: list[int],
    ) -> dict[int, float]: ...

    def status(self) -> dict[str, Any]: ...


def tokenize_zh(text: str) -> list[str]:
    """Tokenize Chinese financial text for BM25 without losing exact numbers."""
    output: list[str] = []
    for raw_token in jieba.cut_for_search(text.lower(), HMM=True):
        token = raw_token.strip()
        if not token or token in _QUESTION_WORDS or not _TOKEN_RE.match(token):
            continue
        if len(token) == 1 and not token.isdigit():
            continue
        output.append(token)
    return output


def corpus_sha256(documents: Iterable[SearchDocument]) -> str:
    digest = hashlib.sha256()
    for document in sorted(documents, key=lambda item: item.chunk_id):
        digest.update(document.chunk_id.encode("utf-8"))
        digest.update(b"\0")
        digest.update(document.content.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


class BM25Index:
    """Small in-memory BM25 index over paragraph-level annual-report blocks."""

    def __init__(
        self,
        documents: list[SearchDocument],
        *,
        k1: float = 1.5,
        b: float = 0.75,
    ):
        self._k1 = k1
        self._b = b
        self.tokens = [tokenize_zh(document.content) for document in documents]
        self.token_sets = [set(tokens) for tokens in self.tokens]
        self._lengths = [len(tokens) for tokens in self.tokens]
        self._average_length = (
            sum(self._lengths) / len(self._lengths) if self._lengths else 1.0
        )
        self._postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for document_index, tokens in enumerate(self.tokens):
            for token, frequency in Counter(tokens).items():
                self._postings[token].append((document_index, frequency))
        document_count = len(documents)
        self._idf = {
            token: math.log(
                1
                + (
                    document_count
                    - len(postings)
                    + 0.5
                )
                / (len(postings) + 0.5)
            )
            for token, postings in self._postings.items()
        }

    def rank(
        self,
        query_tokens: list[str],
        *,
        allowed_indices: set[int],
        top_k: int,
    ) -> dict[int, float]:
        scores: dict[int, float] = defaultdict(float)
        for token in dict.fromkeys(query_tokens):
            idf = self._idf.get(token)
            if idf is None:
                continue
            for document_index, frequency in self._postings[token]:
                if document_index not in allowed_indices:
                    continue
                length_ratio = (
                    self._lengths[document_index] / self._average_length
                )
                denominator = frequency + self._k1 * (
                    1 - self._b + self._b * length_ratio
                )
                scores[document_index] += (
                    idf * frequency * (self._k1 + 1) / denominator
                )
        ordered = sorted(
            scores.items(),
            key=lambda item: (-item[1], item[0]),
        )[:top_k]
        return dict(ordered)


class LocalDenseIndex:
    """Memory-mapped local BGE vectors with lazy ONNX query encoding."""

    def __init__(
        self,
        *,
        index_dir: Path,
        model_name: str,
        cache_dir: Path,
    ):
        self._index_dir = index_dir
        self._model_name = model_name
        self._cache_dir = cache_dir
        self._lock = Lock()
        self._loaded = False
        self._model: Any | None = None
        self._matrix: np.ndarray | None = None
        self._block_ids: list[str] = []
        self._metadata: dict[str, Any] = {}
        self._error: str | None = None

    def status(self) -> dict[str, Any]:
        metadata_path = self._index_dir / "metadata.json"
        metadata: dict[str, Any] = {}
        if metadata_path.is_file():
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                metadata = {}
        return {
            "strategy": "local_dense_vector",
            "ready": (
                (self._index_dir / "embeddings.npy").is_file()
                and (self._index_dir / "block_ids.json").is_file()
                and metadata.get("model_name") == self._model_name
            ),
            "loaded": self._loaded,
            "model_name": self._model_name,
            "document_count": metadata.get("document_count"),
            "error": self._error,
        }

    def search(
        self,
        *,
        query: str,
        documents: list[SearchDocument],
        allowed_indices: set[int],
        top_k: int,
    ) -> dict[int, float]:
        self._ensure_loaded(documents)
        if self._matrix is None or not allowed_indices:
            return {}
        model = self._ensure_model()
        query_vector = np.asarray(
            next(iter(model.query_embed(query))),
            dtype=np.float32,
        )
        norm = float(np.linalg.norm(query_vector))
        if norm == 0:
            return {}
        query_vector /= norm

        document_index_by_id = {
            document.chunk_id: index
            for index, document in enumerate(documents)
            if index in allowed_indices
        }
        vector_indices = np.fromiter(
            (
                vector_index
                for vector_index, block_id in enumerate(self._block_ids)
                if block_id in document_index_by_id
            ),
            dtype=np.int64,
        )
        if not len(vector_indices):
            return {}
        scores = self._matrix[vector_indices] @ query_vector
        result_count = min(top_k, len(scores))
        if result_count == len(scores):
            local_indices = np.arange(len(scores))
        else:
            local_indices = np.argpartition(scores, -result_count)[-result_count:]
        ordered = local_indices[np.argsort(scores[local_indices])[::-1]]
        return {
            document_index_by_id[self._block_ids[int(vector_indices[local_index])]]:
                float(scores[local_index])
            for local_index in ordered
        }

    def _ensure_loaded(self, documents: list[SearchDocument]) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            try:
                metadata = json.loads(
                    (self._index_dir / "metadata.json").read_text(
                        encoding="utf-8"
                    )
                )
                if metadata.get("model_name") != self._model_name:
                    raise RuntimeError(
                        "Dense index model does not match EMBEDDING_MODEL"
                    )
                actual_digest = corpus_sha256(documents)
                if metadata.get("corpus_sha256") != actual_digest:
                    raise RuntimeError(
                        "Dense index is stale; run build-search-index again"
                    )
                block_ids = json.loads(
                    (self._index_dir / "block_ids.json").read_text(
                        encoding="utf-8"
                    )
                )
                matrix = np.load(
                    self._index_dir / "embeddings.npy",
                    mmap_mode="r",
                    allow_pickle=False,
                )
                if matrix.ndim != 2 or matrix.shape[0] != len(block_ids):
                    raise RuntimeError("Dense index files have incompatible shapes")
                self._metadata = metadata
                self._block_ids = [str(value) for value in block_ids]
                self._matrix = matrix
                self._loaded = True
                self._error = None
            except (OSError, ValueError, RuntimeError) as exc:
                self._error = str(exc)
                raise RuntimeError(
                    f"Local dense index is unavailable: {exc}"
                ) from exc

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                from fastembed import TextEmbedding

                self._cache_dir.mkdir(parents=True, exist_ok=True)
                self._model = TextEmbedding(
                    model_name=self._model_name,
                    cache_dir=str(self._cache_dir),
                )
        return self._model


class LocalCrossEncoderReranker:
    """Lazy local cross-encoder with an explainable fusion fallback."""

    def __init__(
        self,
        *,
        model_name: str,
        cache_dir: Path,
        batch_size: int = 8,
    ):
        self._model_name = model_name
        self._cache_dir = cache_dir
        self._batch_size = batch_size
        self._lock = Lock()
        self._inference_lock = Lock()
        self._model: Any | None = None
        self._error: str | None = None

    def status(self) -> dict[str, Any]:
        return {
            "strategy": "local_cross_encoder",
            "loaded": self._model is not None,
            "model_name": self._model_name,
            "batch_size": self._batch_size,
            "error": self._error,
        }

    def rerank(
        self,
        *,
        query: str,
        documents: list[SearchDocument],
        candidate_indices: list[int],
    ) -> dict[int, float]:
        if not candidate_indices:
            return {}
        try:
            model = self._ensure_model()
            candidate_texts = [
                (
                    f"年报年份：{documents[index].report_year}\n"
                    f"原文：{documents[index].content}"
                )
                for index in candidate_indices
            ]
            with self._inference_lock:
                scores = [
                    float(score)
                    for score in model.rerank(
                        query,
                        candidate_texts,
                        batch_size=self._batch_size,
                    )
                ]
            if len(scores) != len(candidate_indices):
                raise RuntimeError(
                    "Cross-encoder returned an unexpected score count"
                )
            self._error = None
            return dict(zip(candidate_indices, scores, strict=True))
        except Exception as exc:
            self._error = str(exc)
            raise RuntimeError(
                f"Local cross-encoder reranker is unavailable: {exc}"
            ) from exc

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                from fastembed.rerank.cross_encoder import TextCrossEncoder

                self._cache_dir.mkdir(parents=True, exist_ok=True)
                self._model = TextCrossEncoder(
                    model_name=self._model_name,
                    cache_dir=str(self._cache_dir),
                )
        return self._model


class HybridRetriever:
    """Hybrid recall, explainable fusion, then a local cross-encoder rerank."""

    def __init__(
        self,
        *,
        corpus_loader: Callable[[], list[dict[str, Any]]],
        index_dir: Path,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
        model_cache_dir: Path,
        dense_retriever: DenseRetriever | None = None,
        reranker: Reranker | None = None,
        reranker_model_name: str = DEFAULT_RERANKER_MODEL,
        recall_k: int = DEFAULT_RECALL_K,
        rerank_candidate_k: int = DEFAULT_RERANK_CANDIDATE_K,
    ):
        self._corpus_loader = corpus_loader
        self._recall_k = recall_k
        self._rerank_candidate_k = max(
            MAX_FINAL_K,
            int(rerank_candidate_k),
        )
        self._lock = Lock()
        self._documents: list[SearchDocument] | None = None
        self._bm25: BM25Index | None = None
        self._dense = dense_retriever or LocalDenseIndex(
            index_dir=index_dir,
            model_name=model_name,
            cache_dir=model_cache_dir,
        )
        self._reranker = reranker or LocalCrossEncoderReranker(
            model_name=reranker_model_name,
            cache_dir=model_cache_dir,
        )
        self._last_dense_error: str | None = None
        self._last_reranker_error: str | None = None

    def status(self) -> dict[str, Any]:
        return {
            "strategy": (
                "bm25+exact_phrase+dense_vector"
                "+rank_fusion+cross_encoder_rerank"
            ),
            "corpus_loaded": self._documents is not None,
            "corpus_size": (
                len(self._documents) if self._documents is not None else None
            ),
            "bm25_top_k": self._recall_k,
            "vector_top_k": self._recall_k,
            "rerank_candidate_k": self._rerank_candidate_k,
            "final_top_k": [MIN_FINAL_K, MAX_FINAL_K],
            "dense": self._dense.status(),
            "reranker": self._reranker.status(),
            "last_dense_error": self._last_dense_error,
            "last_reranker_error": self._last_reranker_error,
        }

    def search(
        self,
        *,
        query: str,
        years: list[int],
        limit: int,
    ) -> list[dict[str, Any]]:
        query = query.strip()
        if not query:
            raise ValueError("Search query cannot be empty")
        documents, bm25 = self._ensure_corpus()
        allowed_indices = {
            index
            for index, document in enumerate(documents)
            if not years or document.report_year in years
        }
        if not allowed_indices:
            return []

        query_tokens = tokenize_zh(query)
        bm25_scores = bm25.rank(
            query_tokens,
            allowed_indices=allowed_indices,
            top_k=self._recall_k,
        )
        phrase_scores = _phrase_rank(
            query,
            query_tokens,
            documents,
            allowed_indices=allowed_indices,
            top_k=self._recall_k,
        )
        try:
            dense_scores = self._dense.search(
                query=query,
                documents=documents,
                allowed_indices=allowed_indices,
                top_k=self._recall_k,
            )
            self._last_dense_error = None
        except RuntimeError as exc:
            dense_scores = {}
            self._last_dense_error = str(exc)

        candidate_indices = (
            set(bm25_scores) | set(phrase_scores) | set(dense_scores)
        )
        if not candidate_indices:
            return []
        bm25_ranks = _ranks(bm25_scores)
        phrase_ranks = _ranks(phrase_scores)
        dense_ranks = _ranks(dense_scores)
        query_token_set = set(query_tokens)
        ranked: list[tuple[float, int, dict[str, Any]]] = []
        for document_index in candidate_indices:
            channels = []
            score = 0.0
            if document_index in bm25_ranks:
                channels.append("bm25")
                score += 0.42 / math.sqrt(bm25_ranks[document_index])
            if document_index in dense_ranks:
                channels.append("vector")
                score += 0.33 / math.sqrt(dense_ranks[document_index])
            if document_index in phrase_ranks:
                channels.append("phrase")
                score += 0.20 / math.sqrt(phrase_ranks[document_index])
            coverage = (
                len(query_token_set & bm25.token_sets[document_index])
                / len(query_token_set)
                if query_token_set
                else 0.0
            )
            score += 0.05 * coverage
            metadata = {
                "retrieval_rank_score": round(score, 6),
                "fusion_score": round(score, 6),
                "retrieval_channels": channels,
                "bm25_score": round(bm25_scores.get(document_index, 0.0), 6),
                "vector_score": round(dense_scores.get(document_index, 0.0), 6),
                "phrase_score": round(
                    phrase_scores.get(document_index, 0.0), 6
                ),
                "query_term_coverage": round(coverage, 6),
            }
            ranked.append((score, document_index, metadata))

        ranked.sort(
            key=lambda item: (
                -item[0],
                -phrase_scores.get(item[1], 0.0),
                -documents[item[1]].report_year,
                documents[item[1]].page_number,
                documents[item[1]].chunk_id,
            )
        )
        for fusion_rank, (_, _, metadata) in enumerate(ranked, start=1):
            metadata["fusion_rank"] = fusion_rank

        rerank_candidates = ranked[: self._rerank_candidate_k]
        try:
            reranker_scores = self._reranker.rerank(
                query=query,
                documents=documents,
                candidate_indices=[
                    document_index
                    for _, document_index, _ in rerank_candidates
                ],
            )
            if not reranker_scores:
                raise RuntimeError("Reranker returned no scores")
            missing_scores = [
                document_index
                for _, document_index, _ in rerank_candidates
                if document_index not in reranker_scores
            ]
            if missing_scores:
                raise RuntimeError(
                    "Reranker did not score every fusion candidate"
                )
            reranker_order = sorted(
                rerank_candidates,
                key=lambda item: (
                    -reranker_scores[item[1]],
                    -item[0],
                    item[1],
                ),
            )
            for reranker_rank, (_, document_index, metadata) in enumerate(
                reranker_order,
                start=1,
            ):
                fusion_rank = int(metadata["fusion_rank"])
                final_rank_score = (
                    RERANK_FINAL_WEIGHT / math.sqrt(reranker_rank)
                    + FUSION_FINAL_WEIGHT / math.sqrt(fusion_rank)
                )
                metadata.update(
                    {
                        "reranker_applied": True,
                        "reranker_rank": reranker_rank,
                        "reranker_score": round(
                            reranker_scores[document_index],
                            6,
                        ),
                        "final_rank_score": round(final_rank_score, 6),
                        "ranking_stage": "fusion_cross_encoder_blend",
                    }
                )
            final_candidates = sorted(
                reranker_order,
                key=lambda item: (
                    -item[2]["final_rank_score"],
                    -reranker_scores[item[1]],
                    -item[0],
                    item[1],
                ),
            )
            self._last_reranker_error = None
            retrieval_strategy = (
                "bm25+exact_phrase+dense_vector"
                "+rank_fusion+cross_encoder_rerank"
            )
        except RuntimeError as exc:
            self._last_reranker_error = str(exc)
            final_candidates = ranked
            for _, _, metadata in final_candidates:
                metadata.update(
                    {
                        "reranker_applied": False,
                        "reranker_rank": None,
                        "reranker_score": None,
                        "final_rank_score": metadata["fusion_score"],
                        "ranking_stage": "rank_fusion_fallback",
                    }
                )
            retrieval_strategy = (
                "bm25+exact_phrase+dense_vector+rank_fusion_fallback"
            )

        final_k = min(MAX_FINAL_K, max(MIN_FINAL_K, int(limit)))
        output = []
        for rank, (_, document_index, metadata) in enumerate(
            final_candidates[:final_k],
            start=1,
        ):
            output.append(
                {
                    **documents[document_index].payload(),
                    **metadata,
                    "retrieval_rank": rank,
                    "retrieval_strategy": retrieval_strategy,
                }
            )
        return output

    def _ensure_corpus(self) -> tuple[list[SearchDocument], BM25Index]:
        if self._documents is not None and self._bm25 is not None:
            return self._documents, self._bm25
        with self._lock:
            if self._documents is None or self._bm25 is None:
                documents = [
                    SearchDocument.from_mapping(value)
                    for value in self._corpus_loader()
                ]
                documents.sort(key=lambda item: item.chunk_id)
                self._documents = documents
                self._bm25 = BM25Index(documents)
        return self._documents, self._bm25


def _phrase_rank(
    query: str,
    query_tokens: list[str],
    documents: list[SearchDocument],
    *,
    allowed_indices: set[int],
    top_k: int,
) -> dict[int, float]:
    phrases = _exact_phrases(query, query_tokens)
    if not phrases:
        return {}
    scores: dict[int, float] = {}
    for document_index in allowed_indices:
        compact_content = _compact(documents[document_index].content)
        score = 0.0
        for phrase in phrases:
            compact_phrase = _compact(phrase)
            if not compact_phrase:
                continue
            occurrence_count = compact_content.count(compact_phrase)
            if occurrence_count:
                length_weight = 1 + min(len(compact_phrase), 16) / 16
                score += min(occurrence_count, 3) * length_weight
        if score:
            scores[document_index] = score
    return dict(
        sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:top_k]
    )


def _exact_phrases(query: str, query_tokens: list[str]) -> list[str]:
    phrases = [match.strip() for match in _QUOTED_RE.findall(query)]
    compact_query = _compact(query)
    for question_word in sorted(_QUESTION_WORDS, key=len, reverse=True):
        compact_query = compact_query.replace(question_word, "")
    if len(compact_query) >= 2:
        phrases.append(compact_query)
    phrases.extend(
        token
        for token in query_tokens
        if len(token) >= 2 and token not in _QUESTION_WORDS
    )
    return list(dict.fromkeys(phrases))[:12]


def _compact(value: str) -> str:
    return _SEPARATOR_RE.sub("", value.lower())


def _ranks(scores: dict[int, float]) -> dict[int, int]:
    return {
        document_index: rank
        for rank, (document_index, _) in enumerate(
            sorted(scores.items(), key=lambda item: (-item[1], item[0])),
            start=1,
        )
    }
