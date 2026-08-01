"""Read-only smoke test against the configured PostgreSQL database."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.main import app


def main() -> None:
    with TestClient(app) as client:
        health = client.get("/api/health")
        health.raise_for_status()
        overview = client.get("/api/overview")
        overview.raise_for_status()

        overview_data = overview.json()
        key_metrics = overview_data.get("key_metrics", {})
        revenue = key_metrics.get("operating_revenue", [])
        if not revenue:
            raise RuntimeError("Operating revenue metric is missing")

        fact_id = revenue[-1]["fact_id"]
        evidence = client.get(f"/api/facts/{fact_id}/evidence")
        evidence.raise_for_status()

        print("database:", health.json()["database_status"])
        print("counts:", overview_data["counts"])
        print("revenue years:", len(revenue))
        print("evidence page:", evidence.json()["page_number"])


if __name__ == "__main__":
    main()
