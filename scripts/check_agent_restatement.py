"""Regression check for the 2024 operating-cost restatement question."""

from __future__ import annotations

import json
import re

import httpx


QUESTION = "2024 年营业成本为什么重列？回到原文说明"


def main() -> None:
    with httpx.Client(timeout=180) as client:
        response = client.post(
            "http://127.0.0.1:8000/api/agent/chat",
            json={"question": QUESTION, "history": []},
        )

    try:
        payload = response.json()
    except ValueError:
        payload = {"raw": response.text}

    print(
        json.dumps(
            {"status_code": response.status_code, "payload": payload},
            ensure_ascii=False,
            indent=2,
        )
    )
    if response.status_code != 200:
        raise AssertionError(
            f"FAIL: Agent returned HTTP {response.status_code}: {payload}"
        )
    if not payload.get("answer"):
        raise AssertionError("FAIL: Agent returned no answer")
    answer = str(payload["answer"])
    protocol_markers = ("DSML", "tool_calls", "<｜｜", "<invoke")
    if any(marker in answer for marker in protocol_markers):
        raise AssertionError(
            "FAIL: Agent leaked an internal tool-call protocol in its answer"
        )
    compact_answer = re.sub(r"\s+", "", answer)
    if "解释第18号" not in compact_answer or "PDF" not in answer:
        raise AssertionError(
            "FAIL: Agent answer did not explain the restatement with PDF evidence"
        )
    unsupported_claims = ("从销售费用", "不影响净利润")
    if any(claim in compact_answer for claim in unsupported_claims):
        raise AssertionError(
            "FAIL: Agent presented an unsupported accounting inference as fact"
        )
    if not payload.get("tool_trace"):
        raise AssertionError("FAIL: Agent answered without a tool trace")
    print("PASS: restatement question completed with evidence tools")


if __name__ == "__main__":
    main()
