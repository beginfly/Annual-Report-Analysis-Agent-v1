from __future__ import annotations

import json
from pathlib import Path

from .config import ProjectConfig
from .extractor import ProcessedReport, process_report
from .quality import run_quality_checks
from .staging import write_staging
from .validation import validate_staging


def process_all(config: ProjectConfig) -> dict:
    reports: list[ProcessedReport] = []
    for spec in config.reports:
        reports.append(process_report(config, spec))
    quality = run_quality_checks(reports, config.generated_report_dir)
    counts = write_staging(
        config.staging_dir,
        reports,
        schema_path=config.root / "database" / "migrations" / "001_initial.sql",
    )
    validation = validate_staging(config)
    summary = {
        "reports": len(reports),
        "report_years": [report.filing["report_year"] for report in reports],
        "staging_counts": counts,
        "quality": quality["status_counts"],
        "staging_validation": validation["status"],
    }
    config.generated_report_dir.mkdir(parents=True, exist_ok=True)
    (config.generated_report_dir / "processing_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary
