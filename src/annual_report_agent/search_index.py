from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from fastembed import TextEmbedding
import numpy as np

from .chunking import build_search_chunks


DEFAULT_MODEL = "BAAI/bge-small-zh-v1.5"


def build_search_index(
    *,
    processed_dir: Path,
    output_dir: Path,
    model_cache_dir: Path,
    model_name: str = DEFAULT_MODEL,
    batch_size: int = 64,
) -> dict[str, Any]:
    documents = _load_documents(processed_dir)
    if not documents:
        raise RuntimeError(f"No processed content blocks found in {processed_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    model_cache_dir.mkdir(parents=True, exist_ok=True)
    model = TextEmbedding(
        model_name=model_name,
        cache_dir=str(model_cache_dir),
    )
    vectors = np.asarray(
        list(
            model.passage_embed(
                [document["content"] for document in documents],
                batch_size=batch_size,
            )
        ),
        dtype=np.float32,
    )
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    vectors = vectors / np.where(norms == 0, 1, norms)

    block_ids = [document["block_id"] for document in documents]
    metadata = {
        "format_version": 1,
        "model_name": model_name,
        "vector_dimension": int(vectors.shape[1]),
        "document_count": len(documents),
        "corpus_sha256": _corpus_sha256(documents),
        "built_at": datetime.now(timezone.utc).isoformat(),
        "source": "data/processed/*/blocks.jsonl",
    }
    _atomic_numpy(output_dir / "embeddings.npy", vectors)
    _atomic_text(
        output_dir / "block_ids.json",
        json.dumps(block_ids, ensure_ascii=False),
    )
    _atomic_text(
        output_dir / "metadata.json",
        json.dumps(metadata, ensure_ascii=False, indent=2),
    )
    return metadata


def _load_documents(processed_dir: Path) -> list[dict[str, str]]:
    blocks: list[dict[str, Any]] = []
    for blocks_path in sorted(processed_dir.glob("CATL_*/blocks.jsonl")):
        report_year = int(blocks_path.parent.name.rsplit("_", 1)[-1])
        with blocks_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                row = json.loads(line)
                document_id, page_number = _source_location(
                    str(row["source_anchor"])
                )
                blocks.append(
                    {
                        **row,
                        "report_year": report_year,
                        "page_number": page_number,
                        "document_id": document_id,
                    }
                )
    return [
        {
            "block_id": str(chunk["chunk_id"]),
            "content": str(chunk["content"]),
        }
        for chunk in build_search_chunks(blocks)
    ]


def _corpus_sha256(documents: list[dict[str, str]]) -> str:
    digest = hashlib.sha256()
    for document in documents:
        digest.update(document["block_id"].encode("utf-8"))
        digest.update(b"\0")
        digest.update(document["content"].encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _source_location(source_anchor: str) -> tuple[str, int]:
    match = re.match(
        r"^annual-report://(.+?)/page/(\d+)/block/",
        source_anchor,
    )
    if not match:
        raise ValueError(f"Invalid block source anchor: {source_anchor}")
    return match.group(1), int(match.group(2))


def _atomic_numpy(path: Path, value: np.ndarray) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("wb") as handle:
        np.save(handle, value, allow_pickle=False)
    temporary.replace(path)


def _atomic_text(path: Path, value: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(value, encoding="utf-8")
    temporary.replace(path)
