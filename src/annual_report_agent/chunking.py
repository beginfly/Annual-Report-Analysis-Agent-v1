from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable

from .util import stable_id


_PAGE_NUMBER_RE = re.compile(r"^\d{1,4}$")


@dataclass(frozen=True)
class SourceBlock:
    block_id: str
    page_id: str
    block_index: int
    block_type: str
    content: str
    source_anchor: str
    report_year: int
    page_number: int
    document_id: str

    @classmethod
    def from_mapping(cls, value: dict[str, Any]) -> "SourceBlock":
        return cls(
            block_id=str(value["block_id"]),
            page_id=str(value["page_id"]),
            block_index=int(value["block_index"]),
            block_type=str(value["block_type"]),
            content=str(value["content"]).strip(),
            source_anchor=str(value["source_anchor"]),
            report_year=int(value["report_year"]),
            page_number=int(value["page_number"]),
            document_id=str(value["document_id"]),
        )


def build_search_chunks(
    rows: Iterable[dict[str, Any]],
    *,
    target_chars: int = 240,
    max_chars: int = 520,
    minimum_chars: int = 40,
) -> list[dict[str, Any]]:
    """Merge PDF line-like blocks into page-local retrieval chunks."""
    pages: dict[str, list[SourceBlock]] = {}
    for value in rows:
        block = SourceBlock.from_mapping(value)
        if _skip_block(block):
            continue
        pages.setdefault(block.page_id, []).append(block)

    chunks: list[dict[str, Any]] = []
    for page_blocks in pages.values():
        page_blocks.sort(key=lambda item: item.block_index)
        groups = _page_groups(
            page_blocks,
            target_chars=target_chars,
            max_chars=max_chars,
        )
        if len(groups) > 1 and _content_length(groups[-1]) < minimum_chars:
            groups[-2].extend(groups.pop())
        for blocks in groups:
            content = "\n".join(block.content for block in blocks).strip()
            if len(content) < minimum_chars:
                continue
            first = blocks[0]
            last = blocks[-1]
            chunk_id = stable_id(
                first.page_id,
                first.block_id,
                last.block_id,
                prefix="chunk_",
            )
            chunks.append(
                {
                    "chunk_id": chunk_id,
                    "block_id": first.block_id,
                    "page_id": first.page_id,
                    "block_index": first.block_index,
                    "block_type": first.block_type,
                    "content": content,
                    "source_anchor": first.source_anchor,
                    "context_source_anchors": [
                        block.source_anchor for block in blocks
                    ],
                    "report_year": first.report_year,
                    "page_number": first.page_number,
                    "document_id": first.document_id,
                }
            )
    chunks.sort(key=lambda item: item["chunk_id"])
    return chunks


def _page_groups(
    blocks: list[SourceBlock],
    *,
    target_chars: int,
    max_chars: int,
) -> list[list[SourceBlock]]:
    groups: list[list[SourceBlock]] = []
    current: list[SourceBlock] = []
    current_length = 0
    for block in blocks:
        block_length = len(block.content)
        starts_new_section = block.block_type == "heading" and current_length >= 80
        exceeds_limit = current and current_length + block_length > max_chars
        if starts_new_section or exceeds_limit:
            groups.append(current)
            current = []
            current_length = 0
        current.append(block)
        current_length += block_length
        if current_length >= target_chars:
            groups.append(current)
            current = []
            current_length = 0
    if current:
        groups.append(current)
    return groups


def _content_length(blocks: list[SourceBlock]) -> int:
    return sum(len(block.content) for block in blocks)


def _skip_block(block: SourceBlock) -> bool:
    compact = re.sub(r"\s+", "", block.content)
    return (
        not compact
        or bool(_PAGE_NUMBER_RE.fullmatch(compact))
        or (
            len(compact) < 80
            and "年度报告全文" in compact
        )
    )
