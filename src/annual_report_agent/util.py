from __future__ import annotations

import hashlib
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable


WHITESPACE_RE = re.compile(r"[ \t\u3000]+")
NUMBER_RE = re.compile(
    r"^\s*(?:人民币)?[¥￥]?\s*"
    r"(?P<negative>\()?"
    r"(?P<number>[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"\)?\s*(?:元|千元|万元|百万元|亿元|%|％)?\s*$"
)


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    lines = [WHITESPACE_RE.sub(" ", line).strip() for line in value.splitlines()]
    return "\n".join(line for line in lines if line)


def single_line(value: str | None) -> str:
    return WHITESPACE_RE.sub(" ", normalize_text(value).replace("\n", " ")).strip()


def stable_id(*parts: object, prefix: str = "") -> str:
    raw = "|".join(str(part) for part in parts)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]
    return f"{prefix}{digest}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_decimal(value: str | None) -> Decimal | None:
    text = single_line(value)
    if not text or text in {"-", "—", "–", "－", "不适用", "N/A", "n/a"}:
        return None
    match = NUMBER_RE.match(text)
    if not match:
        return None
    number = match.group("number").replace(",", "")
    try:
        parsed = Decimal(number)
    except InvalidOperation:
        return None
    if match.group("negative") and parsed > 0:
        parsed = -parsed
    return parsed


def bbox_tuple(value: Iterable[float] | None) -> tuple[float, float, float, float] | None:
    if value is None:
        return None
    items = tuple(round(float(item), 3) for item in value)
    return items if len(items) == 4 else None


def overlap_ratio(
    inner: tuple[float, float, float, float],
    outer: tuple[float, float, float, float],
) -> float:
    x0 = max(inner[0], outer[0])
    y0 = max(inner[1], outer[1])
    x1 = min(inner[2], outer[2])
    y1 = min(inner[3], outer[3])
    intersection = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    area = max(1.0, (inner[2] - inner[0]) * (inner[3] - inner[1]))
    return intersection / area


def anchor(document_id: str, page: int, *path: object) -> str:
    suffix = "/".join(str(part) for part in path)
    base = f"annual-report://{document_id}/page/{page}"
    return f"{base}/{suffix}" if suffix else base

