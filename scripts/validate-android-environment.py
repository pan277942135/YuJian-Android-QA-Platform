#!/usr/bin/env python3
"""Fail-fast preflight for the existing Android SDK, ADB, Emulator and AVD."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from qa_runner.deployment import validate_android_host


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sdk-root", required=True, type=Path)
    parser.add_argument("--adb", required=True, type=Path)
    parser.add_argument("--emulator", required=True, type=Path)
    parser.add_argument("--avd-name", required=True)
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--avd-root", required=True, type=Path)
    args = parser.parse_args()
    try:
        validate_android_host(
            args.sdk_root,
            args.adb,
            args.emulator,
            args.avd_name,
            args.home,
            avd_root=args.avd_root,
            check_kvm=False,
        )
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print("PASS: configured Android SDK, ADB, Emulator and existing AVD paths are valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
