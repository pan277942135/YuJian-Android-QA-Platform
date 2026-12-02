#!/usr/bin/env bash
set -u
umask 077

TLS_HOST="ai-orb-qa-runner.taild037a8.ts.net"
echo "== QA Runner diagnostic snapshot =="
date --utc --iso-8601=seconds
echo "host=$(hostname --fqdn 2>/dev/null || hostname)"
echo "user=$(id -un)"
uname -a

echo "== systemd service and timers =="
systemctl --no-pager --full status qa-runner.service 2>&1 || true
systemctl --no-pager list-timers 'qa-runner-*' 2>&1 || true

echo "== Tailscale and listener =="
tailscale ip -4 2>&1 || true
ip -brief address show tailscale0 2>&1 || true
tailscale status 2>&1 || true
ss -lntp '( sport = :8443 )' 2>&1 || true

echo "== TLS certificate =="
if [[ -r /etc/qa-runner/tls/current/tls.crt ]]; then
  openssl x509 -in /etc/qa-runner/tls/current/tls.crt -noout -subject -issuer -dates -ext subjectAltName 2>&1 || true
else
  echo "Certificate file is missing or unreadable."
fi
openssl s_client -connect "$TLS_HOST:8443" -servername "$TLS_HOST" -verify_hostname "$TLS_HOST" -verify_return_error </dev/null 2>&1 | tail -n 25 || true

echo "== local health =="
curl --silent --show-error --fail --connect-timeout 4 --max-time 8 "https://$TLS_HOST:8443/health" 2>&1 || true
echo

echo "== ADB devices =="
adb devices -l 2>&1 || true

echo "== recent service log =="
journalctl -u qa-runner.service --since '-1 hour' --no-pager -n 120 2>&1 || true
if [[ -r /var/log/qa-runner/qa-runner.log ]]; then
  tail -n 120 /var/log/qa-runner/qa-runner.log 2>&1 || true
fi
