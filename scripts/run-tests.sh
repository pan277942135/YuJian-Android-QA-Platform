#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 -m compileall -q qa_runner tests scripts/*.py
python3 -m unittest discover -s tests -v
for script in scripts/*.sh; do
  bash -n "$script"
done
bash scripts/security-review.sh
echo "PASS: Python compile, unit/API tests, shell syntax, and security checks"
