"""One real-model acceptance question through the FastAPI Agent endpoint."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.main import app


def main() -> None:
    if not os.getenv("DEEPSEEK_API_KEY"):
        raise RuntimeError("Set DEEPSEEK_API_KEY for this process")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    question = (
        "宁德时代2024年和2025年营业收入分别是多少？"
        "请用确定性工具计算2025年同比增长率，并给出PDF证据页。"
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/agent/chat",
            json={"question": question, "history": []},
        )
        response.raise_for_status()
        print(json.dumps(response.json(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
