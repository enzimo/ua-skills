#!/usr/bin/env python3
"""Convert a document or supported URL to Markdown with MarkItDown."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path


SUPPORTED_URL_SCHEMES = {"http", "https"}


def _looks_like_url(value: str) -> bool:
    if "://" in value:
        return True
    lower = value.lower()
    return lower.startswith(("file:", "javascript:", "data:", "gopher:", "ftp:"))


def _is_valid_http_url(value: str) -> bool:
    if not value or any(ch.isspace() or ord(ch) < 32 for ch in value):
        return False
    parsed = urllib.parse.urlparse(value)
    return parsed.scheme.lower() in SUPPORTED_URL_SCHEMES and bool(parsed.netloc)


def _safe_cli_path(value: str) -> str:
    return f"./{value}" if value.startswith("-") else value


def build_command(args: argparse.Namespace) -> list[str]:
    markitdown = shutil.which("markitdown")
    if markitdown:
        command = [markitdown]
    else:
        uvx = shutil.which("uvx")
        if not uvx:
            raise RuntimeError(
                "Neither 'markitdown' nor 'uvx' is available. Install with: "
                "python -m pip install 'markitdown[all]'"
            )
        command = [uvx, "--from", "markitdown[all]", "markitdown"]

    if args.use_plugins:
        command.append("--use-plugins")

    if args.docintel_endpoint:
        command.extend(["-d", "-e", args.docintel_endpoint])

    source_arg = args.source if _looks_like_url(args.source) else _safe_cli_path(args.source)
    command.append(source_arg)

    if args.output:
        command.extend(["-o", _safe_cli_path(str(args.output))])

    return command


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert a document or supported URL to Markdown with MarkItDown."
    )
    parser.add_argument("source", help="Input file path or supported URL.")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Markdown output path. If omitted, Markdown is written to stdout.",
    )
    parser.add_argument(
        "--use-plugins",
        action="store_true",
        help="Enable installed MarkItDown plugins.",
    )
    parser.add_argument(
        "--docintel-endpoint",
        help="Azure Document Intelligence endpoint to pass to MarkItDown.",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    if args.docintel_endpoint and not _is_valid_http_url(args.docintel_endpoint):
        print(
            f"Invalid --docintel-endpoint (expected http:// or https:// URL): "
            f"{args.docintel_endpoint}",
            file=sys.stderr,
        )
        return 2

    is_url = _looks_like_url(args.source)
    if is_url:
        if not _is_valid_http_url(args.source):
            print(
                f"Unsupported URL (expected http:// or https:// with host): {args.source}",
                file=sys.stderr,
            )
            return 2
    else:
        source_path = Path(args.source)
        if not source_path.exists():
            print(f"Input does not exist: {source_path}", file=sys.stderr)
            return 2
        if source_path.is_dir():
            print(f"Input is a directory, expected a file: {source_path}", file=sys.stderr)
            return 2

    if args.output and args.output.is_dir():
        print(f"Output path is a directory, expected a file: {args.output}", file=sys.stderr)
        return 2

    try:
        command = build_command(args)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 127

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)

    result = subprocess.run(command, check=False)
    if result.returncode != 0:
        return result.returncode

    if args.output and (not args.output.exists() or args.output.stat().st_size == 0):
        print(f"MarkItDown completed but output is empty: {args.output}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
