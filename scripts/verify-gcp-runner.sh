#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

RUNNER_HOST="ai-orb-qa-runner.taild037a8.ts.net"
RUNNER_BASE="https://$RUNNER_HOST:8443"
ENV_FILE="/etc/qa-runner/runner.env"
HEALTH_ONLY=0

for arg in "$@"; do
  case "$arg" in
    --health-only) HEALTH_ONLY=1 ;;
    *) echo "Usage: $0 [--health-only]" >&2; exit 2 ;;
  esac
done

if [[ ${EUID} -ne 0 ]]; then
  echo "Run as root so the runner token can be read without printing it." >&2
  exit 1
fi
[[ -r "$ENV_FILE" ]] || { echo "Missing $ENV_FILE." >&2; exit 1; }
TOKEN="$(sed -n 's/^QA_RUNNER_TOKEN=//p' "$ENV_FILE")"
if [[ ! "$TOKEN" =~ ^[A-Za-z0-9_-]{40,}$ ]]; then
  echo "QA_RUNNER_TOKEN is missing or has an invalid format." >&2
  exit 1
fi
export QA_RUNNER_TOKEN="$TOKEN"
unset TOKEN

/usr/bin/python3 - "$RUNNER_BASE" "$HEALTH_ONLY" <<'PY'
import json
import os
import ssl
import sys
import urllib.error
import urllib.request

base, health_only = sys.argv[1], sys.argv[2] == "1"
context = ssl.create_default_context()

def get(path, authenticated=False):
    headers = {"Accept": "application/json"}
    if authenticated:
        headers["Authorization"] = "Bearer " + os.environ["QA_RUNNER_TOKEN"]
    request = urllib.request.Request(base + path, headers=headers, method="GET")
    with urllib.request.urlopen(request, context=context, timeout=8) as response:
        return response.status, response.read()

status, body = get("/health")
health = json.loads(body)
if status != 200 or health.get("status") != "ok":
    raise SystemExit("HTTPS health endpoint did not return status=ok")
print("PASS: verified HTTPS certificate and /health response")

if not health_only:
    status, body = get("/api/v1/device", authenticated=True)
    device = json.loads(body)
    if status != 200 or not device.get("connected") or not device.get("target_serial"):
        raise SystemExit("Authenticated device discovery did not find an online emulator")
    status, body = get("/api/v1/emulator", authenticated=True)
    emulator = json.loads(body)
    if status != 200 or emulator.get("api_level") != "36" or not emulator.get("is_emulator"):
        raise SystemExit("Emulator API check failed: expected an Android 16/API 36 emulator")
    print("PASS: Bearer authentication, emulator discovery, and Android API 36")
    print(json.dumps({"serial": emulator.get("serial"), "model": emulator.get("model"), "api_level": emulator.get("api_level"), "configured_name": emulator.get("configured_name")}, sort_keys=True))
PY

unset QA_RUNNER_TOKEN
systemctl is-active --quiet qa-runner.service
echo "PASS: qa-runner.service is active"
