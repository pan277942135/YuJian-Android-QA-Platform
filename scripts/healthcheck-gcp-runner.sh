#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

RUNNER_URL="https://ai-orb-qa-runner.taild037a8.ts.net:8443/health"
if curl --silent --show-error --fail --connect-timeout 4 --max-time 8 "$RUNNER_URL" >/dev/null; then
  exit 0
fi

logger -t qa-runner-health "HTTPS health check failed; requesting systemd recovery"
if systemctl is-active --quiet qa-runner.service; then
  systemctl restart qa-runner.service
else
  systemctl start qa-runner.service
fi
