from __future__ import annotations

import argparse
import json
import os

from .config import load_config
from .downloader import download_all
from .pipeline import process_all
from .postgres import load_postgres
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
    else:
        raise AssertionError(args.command)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
