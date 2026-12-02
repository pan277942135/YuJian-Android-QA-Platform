#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

fail() { echo "FAIL: $*" >&2; exit 1; }

if rg -n --glob '*.py' --glob '*.sh' --glob '!security-review.sh' 'shell\s*=\s*True|verify\s*=\s*False|curl[^\n]*[[:space:]]-k([[:space:]]|$)|curl[^\n]*--insecure' qa_runner scripts; then
  fail "unsafe shell execution or TLS verification bypass found"
fi
if find qa_runner scripts systemd -type f \( -name '*.pem' -o -name '*.key' -o -name '*.p12' \) -print -quit | rg .; then
  fail "private key or certificate material must not be stored in source"
fi
if rg -n 'QA_RUNNER_TOKEN=[A-Fa-f0-9]{40,}' --glob '!*.md' .; then
  fail "a token literal appears in the repository"
fi
rg -q 'TLSv1_2' qa_runner/server.py || fail "TLS 1.2 minimum is missing"
rg -q 'compare_digest' qa_runner/app.py || fail "constant-time bearer comparison is missing"
rg -q 'fcntl\.flock' qa_runner/locking.py || fail "cross-process ADB lock is missing"
rg -q '100\.64\.0\.0/10' qa_runner/config.py || fail "Tailscale bind range check is missing"
rg -q 'NoNewPrivileges=true' systemd/qa-runner.service || fail "systemd privilege hardening is missing"
echo "PASS: source, TLS, authentication, binding, lock, and systemd security checks"
