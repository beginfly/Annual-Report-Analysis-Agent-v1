from __future__ import annotations

import hashlib
import json
import time
import urllib.request
from pathlib import Path

from .config import ProjectConfig, ReportSpec
from .util import sha256_file


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 Chrome/126.0 Safari/537.36 "
    "AnnualReportAnalysisAgent/0.1"
)


def download_report(config: ProjectConfig, spec: ReportSpec, force: bool = False) -> dict:
    config.raw_pdf_dir.mkdir(parents=True, exist_ok=True)
    target = config.raw_pdf_dir / spec.filename
    if target.exists() and not force:
        if target.read_bytes()[:5] != b"%PDF-":
            raise ValueError(f"Existing file is not a PDF: {target}")
        return _metadata(spec, target, "existing")

    request = urllib.request.Request(
        spec.source_url,
        headers={
            "User-Agent": USER_AGENT,
            "Referer": "https://www.cninfo.com.cn/",
            "Accept": "application/pdf,*/*",
        },
    )
    temporary = target.with_suffix(".pdf.part")
    with urllib.request.urlopen(request, timeout=120) as response:
        with temporary.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)

    if temporary.read_bytes()[:5] != b"%PDF-":
        temporary.unlink(missing_ok=True)
        raise ValueError(f"Downloaded content is not a PDF: {spec.source_url}")
    temporary.replace(target)
    return _metadata(spec, target, "downloaded")


def download_all(config: ProjectConfig, force: bool = False) -> list[dict]:
    results = []
    for index, spec in enumerate(config.reports):
        results.append(download_report(config, spec, force=force))
        if index < len(config.reports) - 1:
            time.sleep(0.3)
    manifest_path = config.raw_pdf_dir / "download_manifest.json"
    manifest_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return results


def _metadata(spec: ReportSpec, path: Path, status: str) -> dict:
    return {
        "report_year": spec.report_year,
        "announcement_id": spec.announcement_id,
        "source_url": spec.source_url,
        "filename": path.name,
        "byte_size": path.stat().st_size,
        "sha256": sha256_file(path),
        "status": status,
    }

