from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class EntitySpec:
    entity_id: str
    stock_code: str
    stock_exchange: str
    name: str
    short_name: str


@dataclass(frozen=True)
class ReportSpec:
    report_year: int
    announcement_date: str
    announcement_id: str
    source_url: str

    @property
    def filing_id(self) -> str:
        return f"CN-A-300750-AR-{self.report_year}"

    @property
    def document_id(self) -> str:
        return f"{self.filing_id}-PDF"

    @property
    def filename(self) -> str:
        return f"CATL_{self.report_year}_annual_report.pdf"


@dataclass(frozen=True)
class ProjectConfig:
    root: Path
    entity: EntitySpec
    reports: tuple[ReportSpec, ...]

    @property
    def raw_pdf_dir(self) -> Path:
        return self.root / "data" / "raw" / "pdfs"

    @property
    def processed_dir(self) -> Path:
        return self.root / "data" / "processed"

    @property
    def staging_dir(self) -> Path:
        return self.root / "data" / "staging" / "postgres"

    @property
    def generated_report_dir(self) -> Path:
        return self.root / "reports" / "generated"

    @property
    def search_index_dir(self) -> Path:
        return self.root / "data" / "search_index"

    @property
    def model_cache_dir(self) -> Path:
        return self.root / ".cache" / "fastembed"


def load_config(root: Path | None = None) -> ProjectConfig:
    project_root = root or Path(__file__).resolve().parents[2]
    payload = json.loads(
        (project_root / "config" / "reports.json").read_text(encoding="utf-8")
    )
    return ProjectConfig(
        root=project_root,
        entity=EntitySpec(**payload["entity"]),
        reports=tuple(ReportSpec(**item) for item in payload["reports"]),
    )
