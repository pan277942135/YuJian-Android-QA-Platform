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
if rg -n '/usr/bin/'"adb" qa_runner scripts systemd docs tests; then
  fail "a stale hard-coded ADB path appears in the repository"
fi
rg -q 'TLSv1_2' qa_runner/server.py || fail "TLS 1.2 minimum is missing"
rg -q 'compare_digest' qa_runner/app.py || fail "constant-time bearer comparison is missing"
rg -q 'fcntl\.flock' qa_runner/locking.py || fail "cross-process ADB lock is missing"
rg -q '100\.64\.0\.0/10' qa_runner/config.py || fail "Tailscale bind range check is missing"
rg -q 'NoNewPrivileges=true' systemd/qa-runner.service || fail "systemd privilege hardening is missing"
rg -q 'tcp:127\.0\.0\.1:5037' scripts/run-adb-server.sh || fail "ADB Server is not restricted to IPv4 loopback"
rg -q 'IPAddressDeny=any' systemd/qa-adb-server.service || fail "ADB Server systemd network deny policy is missing"
rg -q 'IPAddressAllow=localhost' systemd/qa-adb-server.service || fail "ADB Server loopback allow policy is missing"
rg -q '^User=cggmumu$' systemd/qa-adb-server.service || fail "ADB Server does not run as the existing Android owner"
rg -q '^User=cggmumu$' systemd/qa-emulator.service || fail "Emulator does not run as its existing owner"
if rg -n --glob '!security-review.sh' 'usermod.*(cggmumu|kvm)|usermod.*-aG' scripts; then
  fail "deployment scripts must not expand user group membership"
fi
echo "PASS: source, TLS, authentication, binding, lock, and systemd security checks"
