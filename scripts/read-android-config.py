#!/usr/bin/env python3
"""Read one non-secret value from the root-owned Android SDK environment file."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qa_runner.deployment import read_env_file


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("env_file", type=Path)
    parser.add_argument("key")
    args = parser.parse_args()
    try:
        values = read_env_file(args.env_file)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.key not in values:
        print(f"ERROR: missing {args.key}", file=sys.stderr)
        return 1
    print(values[args.key])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
