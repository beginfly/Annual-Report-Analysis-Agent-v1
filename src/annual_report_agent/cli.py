from __future__ import annotations

import argparse
import json
import os

from .config import load_config
from .downloader import download_all
from .pipeline import process_all
from .postgres import load_postgres
from .search_index import DEFAULT_MODEL, build_search_index
from .validation import validate_staging


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="annual-report-data",
        description="Download, parse, stage and load evidence-linked annual-report data.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    download = subparsers.add_parser("download", help="Download official CNInfo PDFs")
    download.add_argument("--force", action="store_true")
    subparsers.add_parser("process", help="Process all configured reports")
    subparsers.add_parser(
        "validate", help="Validate PostgreSQL CSV and retained SQL offline"
    )
    run_all = subparsers.add_parser("all", help="Download and process all reports")
    run_all.add_argument("--force-download", action="store_true")
    load = subparsers.add_parser("load-postgres", help="Load staging CSV into PostgreSQL")
    load.add_argument("--dsn", default=os.getenv("DATABASE_URL"))
    load.add_argument("--truncate", action="store_true")
    search_index = subparsers.add_parser(
        "build-search-index",
        help="Build local Chinese dense vectors for hybrid text retrieval",
    )
    search_index.add_argument(
        "--model",
        default=os.getenv("EMBEDDING_MODEL", DEFAULT_MODEL),
    )
    search_index.add_argument("--batch-size", type=int, default=64)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    config = load_config()
    if args.command == "download":
        result = download_all(config, force=args.force)
    elif args.command == "process":
        result = process_all(config)
    elif args.command == "all":
        download_all(config, force=args.force_download)
        result = process_all(config)
    elif args.command == "validate":
        result = validate_staging(config)
    elif args.command == "load-postgres":
        if not args.dsn:
            raise SystemExit("Provide --dsn or DATABASE_URL")
        load_postgres(config.root, args.dsn, truncate=args.truncate)
        result = {"loaded": True}
    elif args.command == "build-search-index":
        result = build_search_index(
            processed_dir=config.processed_dir,
            output_dir=config.search_index_dir,
            model_cache_dir=config.model_cache_dir,
            model_name=args.model,
            batch_size=args.batch_size,
        )
    else:
        raise AssertionError(args.command)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
