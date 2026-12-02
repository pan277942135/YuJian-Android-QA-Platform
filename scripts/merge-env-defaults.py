#!/usr/bin/env python3
"""Add missing non-secret systemd EnvironmentFile settings without rotating secrets."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from qa_runner.deployment import merge_env_defaults


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("env_file", type=Path)
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--replace-empty", action="append", default=[])
    args = parser.parse_args()
    defaults = {}
    for item in args.set:
        if "=" not in item:
            parser.error("--set expects KEY=VALUE")
        key, value = item.split("=", 1)
        if key in defaults:
            parser.error(f"duplicate default: {key}")
        defaults[key] = value
    try:
        changed = merge_env_defaults(args.env_file, defaults, replace_empty=args.replace_empty)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print("Environment defaults added." if changed else "Environment defaults already present.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
