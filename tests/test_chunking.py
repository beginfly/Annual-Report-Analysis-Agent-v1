from annual_report_agent.chunking import build_search_chunks


def block(
    block_id: str,
    block_index: int,
    content: str,
    *,
    block_type: str = "paragraph",
) -> dict:
    return {
        "block_id": block_id,
        "page_id": "page_1",
        "block_index": block_index,
        "block_type": block_type,
        "content": content,
        "source_anchor": f"annual-report://doc/page/1/block/{block_id}",
        "report_year": 2025,
        "page_number": 1,
        "document_id": "doc",
    }


def test_build_search_chunks_merges_pdf_lines_and_keeps_anchors() -> None:
    chunks = build_search_chunks(
        [
            block("header", 0, "宁德时代新能源科技股份有限公司2025年年度报告全文"),
            block("heading", 1, "营业收入变化原因", block_type="heading"),
            block("line_1", 2, "公司营业收入增长主要受海外市场需求提升影响，"),
            block("line_2", 3, "同时储能电池销量增长进一步提高了营业收入。"),
            block("page_no", 4, "1"),
        ],
        target_chars=80,
    )

    assert len(chunks) == 1
    assert chunks[0]["block_id"] == "heading"
    assert "海外市场需求提升" in chunks[0]["content"]
    assert len(chunks[0]["context_source_anchors"]) == 3
    assert "年度报告全文" not in chunks[0]["content"]


def test_build_search_chunks_drops_pages_without_meaningful_content() -> None:
    chunks = build_search_chunks(
        [
            block("header", 0, "宁德时代2025年年度报告全文"),
            block("page_no", 1, "1"),
        ]
    )

    assert chunks == []
