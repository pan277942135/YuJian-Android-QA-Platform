#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

APP_ROOT="/opt/qa-runner"
UNITS=(
  qa-runner-healthcheck.timer
  qa-runner-cert-refresh.timer
  qa-runner-healthcheck.service
  qa-runner-cert-refresh.service
  qa-runner.service
  qa-emulator.service
  qa-adb-server.service
)
[[ $# -eq 0 ]] || { echo "Usage: $0 (configuration, credentials, Evidence, SDK and AVD are always retained)" >&2; exit 2; }
[[ ${EUID} -eq 0 ]] || { echo "Run as root on the GCP VM." >&2; exit 1; }

OWNED_INSTALL=0
if [[ -L "$APP_ROOT/current" ]]; then
  CURRENT_DIR="$(readlink -f "$APP_ROOT/current")"
  [[ "$CURRENT_DIR" == "$APP_ROOT/releases/"* && -d "$CURRENT_DIR/systemd" ]] || { echo "Current release is outside $APP_ROOT; refusing removal." >&2; exit 1; }
  OWNED_INSTALL=1
  for unit_name in "${UNITS[@]}"; do
    target="/etc/systemd/system/$unit_name"
    if [[ -e "$target" ]]; then
      [[ -f "$target" && ! -L "$target" && -f "$CURRENT_DIR/systemd/$unit_name" ]] || { echo "$target is not part of the installed release; refusing removal." >&2; exit 1; }
      cmp -s "$CURRENT_DIR/systemd/$unit_name" "$target" || { echo "$target differs from the installed release; refusing to remove modified systemd configuration." >&2; exit 1; }
    fi
  done
elif [[ -e "$APP_ROOT/current" ]]; then
  echo "$APP_ROOT/current exists but is not a symlink; refusing removal." >&2
  exit 1
fi
if [[ $OWNED_INSTALL -eq 0 ]]; then
  for unit_name in "${UNITS[@]}"; do
    [[ ! -e "/etc/systemd/system/$unit_name" ]] || { echo "Unit $unit_name exists but no verified current release is available; refusing removal." >&2; exit 1; }
  done
  echo "No verified QA Runner release is installed."
  exit 0
fi

# Stop only the explicitly managed services. Emulator and ADB shutdown are
# confined to their cggmumu systemd units; no broad process kill is used.
for unit_name in qa-runner-healthcheck.timer qa-runner-cert-refresh.timer qa-runner.service qa-emulator.service qa-adb-server.service qa-runner-healthcheck.service qa-runner-cert-refresh.service; do
  if systemctl is-active --quiet "$unit_name"; then
    systemctl stop "$unit_name"
  fi
done
for unit_name in "${UNITS[@]}"; do
  if systemctl is-enabled --quiet "$unit_name"; then
    systemctl disable "$unit_name"
  fi
done
for unit_name in "${UNITS[@]}"; do
  rm -f -- "/etc/systemd/system/$unit_name"
done
systemctl daemon-reload
for unit_name in "${UNITS[@]}"; do
  systemctl reset-failed "$unit_name" >/dev/null 2>&1 || true
done

CURRENT_DIR="$(readlink -f "$APP_ROOT/current")"
[[ "$CURRENT_DIR" == "$APP_ROOT/releases/"* && -d "$CURRENT_DIR/systemd" ]] || { echo "Current release changed during uninstall; refusing to remove $APP_ROOT." >&2; exit 1; }
rm -rf -- "$APP_ROOT"

echo "QA Runner application and managed units removed."
echo "Retained: /etc/qa-runner (token/TLS), /etc/qa-runner-android.env, /var/lib/qa-runner (Evidence/uploads), /var/log/qa-runner, /var/log/qa-runner-android, Android SDK, AVD, cggmumu user and kvm membership."
