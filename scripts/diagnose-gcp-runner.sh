#!/usr/bin/env bash
set -u
umask 077

TLS_HOST="ai-orb-qa-runner.taild037a8.ts.net"
ANDROID_ENV_FILE="/etc/qa-runner-android.env"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
echo "== QA Runner diagnostic snapshot =="
date --utc --iso-8601=seconds
echo "host=$(hostname --fqdn 2>/dev/null || hostname)"
echo "user=$(id -un)"
uname -a

echo "== systemd service and timers =="
systemctl --no-pager --full status qa-runner.service 2>&1 || true
systemctl --no-pager --full status qa-adb-server.service qa-emulator.service 2>&1 || true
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
if [[ -r "$ANDROID_ENV_FILE" ]]; then
  ADB_BIN="$(python3 "$ROOT/scripts/read-android-config.py" "$ANDROID_ENV_FILE" QA_RUNNER_ADB 2>&1 || true)"
  ADB_SOCKET="$(python3 "$ROOT/scripts/read-android-config.py" "$ANDROID_ENV_FILE" ADB_SERVER_SOCKET 2>&1 || true)"
  echo "adb_path=$ADB_BIN"
  echo "adb_server_socket=$ADB_SOCKET"
  if [[ "$ADB_BIN" == /* && -x "$ADB_BIN" && "$ADB_SOCKET" == "tcp:127.0.0.1:5037" ]]; then
    ADB_LISTENERS="$(ss -ltnH '( sport = :5037 )' 2>&1 || true)"
    if [[ -n "$ADB_LISTENERS" ]] && ! grep -Ev '^[[:space:]]*LISTEN[[:space:]].*[[:space:]](127\.0\.0\.1:5037|\[::1\]:5037)[[:space:]]' <<<"$ADB_LISTENERS"; then
      ADB_SERVER_SOCKET="$ADB_SOCKET" "$ADB_BIN" devices -l 2>&1 || true
    else
      echo "ADB was not invoked because no loopback-only server was confirmed."
    fi
  else
    echo "ADB was not invoked because the configured absolute path or local server socket is invalid."
  fi
else
  echo "Missing $ANDROID_ENV_FILE; ADB was not invoked."
fi

echo "== recent service log =="
journalctl -u qa-runner.service --since '-1 hour' --no-pager -n 120 2>&1 || true
if [[ -r /var/log/qa-runner/qa-runner.log ]]; then
  tail -n 120 /var/log/qa-runner/qa-runner.log 2>&1 || true
fi
for log_file in /var/log/qa-runner-android/adb-server.log /var/log/qa-runner-android/adb-server-error.log /var/log/qa-runner-android/emulator.log /var/log/qa-runner-android/emulator-error.log; do
  if [[ -r "$log_file" ]]; then
    echo "== $log_file =="
    tail -n 80 "$log_file" 2>&1 || true
  fi
done
