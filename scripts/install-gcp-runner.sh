#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_ROOT="/opt/qa-runner"
CONFIG_ROOT="/etc/qa-runner"
ANDROID_CONFIG="/etc/qa-runner-android.env"
SERVICE_USER="qa-runner"
EMULATOR_USER="${QA_RUNNER_EMULATOR_USER:-cggmumu}"
VERSION="$(tr -d '\r\n' < "$ROOT/VERSION")"
DEFAULT_SDK="/opt/android-sdk"
DEFAULT_ADB="$DEFAULT_SDK/platform-tools/adb"
DEFAULT_EMULATOR="$DEFAULT_SDK/emulator/emulator"
DEFAULT_AVD="AIOrb_API36_Pixel2"
DEFAULT_SERIAL="emulator-5554"

fail() { echo "ERROR: $*" >&2; exit 1; }
read_android_setting() {
  local key="$1"
  PYTHONPATH="$ROOT" /usr/bin/python3 - "$ANDROID_CONFIG" "$key" <<'PY'
import sys
from qa_runner.deployment import read_env_file
try:
    values = read_env_file(sys.argv[1])
except FileNotFoundError:
    print("")
else:
    print(values.get(sys.argv[2], ""))
PY
}
read_runner_setting() {
  local key="$1"
  PYTHONPATH="$ROOT" /usr/bin/python3 - "$CONFIG_ROOT/runner.env" "$key" <<'PY'
import sys
from qa_runner.deployment import read_env_file
values = read_env_file(sys.argv[1])
print(values.get(sys.argv[2], ""))
PY
}
[[ ${EUID} -eq 0 ]] || fail "Run this script as root on the GCP VM."
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "Invalid VERSION file."
for command_name in python3 openssl curl tailscale systemctl install groupadd useradd getent id flock stat runuser ss cmp readlink; do
  command -v "$command_name" >/dev/null || fail "Required command is missing: $command_name"
done
[[ -d "$ROOT/qa_runner" && -d "$ROOT/tests" && -d "$ROOT/systemd" ]] || fail "Run from the complete QA Runner deployment package."

if [[ -e "$ANDROID_CONFIG" || -L "$ANDROID_CONFIG" ]]; then
  [[ -f "$ANDROID_CONFIG" && ! -L "$ANDROID_CONFIG" ]] || fail "$ANDROID_CONFIG is not a regular file."
  [[ "$(stat -c '%U:%G:%a' "$ANDROID_CONFIG")" == "root:root:644" ]] || fail "$ANDROID_CONFIG must be root:root mode 0644."
  SDK_ROOT="$(read_android_setting ANDROID_SDK_ROOT)"
  ADB_BIN="$(read_android_setting QA_RUNNER_ADB)"
  EMULATOR_BIN="$(read_android_setting QA_RUNNER_EMULATOR_BIN)"
  AVD_NAME="$(read_android_setting QA_RUNNER_EMULATOR_NAME)"
  DEVICE_SERIAL="$(read_android_setting QA_RUNNER_DEVICE_SERIAL)"
  ADB_SOCKET="$(read_android_setting ADB_SERVER_SOCKET)"
  [[ -n "$SDK_ROOT" && -n "$ADB_BIN" && -n "$EMULATOR_BIN" && -n "$AVD_NAME" && -n "$DEVICE_SERIAL" ]] || fail "$ANDROID_CONFIG is incomplete."
  [[ -z "${ANDROID_SDK_ROOT:-}" || "$ANDROID_SDK_ROOT" == "$SDK_ROOT" ]] || fail "ANDROID_SDK_ROOT conflicts with the existing $ANDROID_CONFIG; edit the managed config after review."
  [[ -z "${QA_RUNNER_ADB:-}" || "$QA_RUNNER_ADB" == "$ADB_BIN" ]] || fail "QA_RUNNER_ADB conflicts with the existing $ANDROID_CONFIG; edit the managed config after review."
  [[ -z "${QA_RUNNER_EMULATOR_BIN:-}" || "$QA_RUNNER_EMULATOR_BIN" == "$EMULATOR_BIN" ]] || fail "QA_RUNNER_EMULATOR_BIN conflicts with the existing $ANDROID_CONFIG; edit the managed config after review."
  [[ -z "${QA_RUNNER_EMULATOR_NAME:-}" || "$QA_RUNNER_EMULATOR_NAME" == "$AVD_NAME" ]] || fail "QA_RUNNER_EMULATOR_NAME conflicts with the existing $ANDROID_CONFIG."
  [[ -z "${QA_RUNNER_DEVICE_SERIAL:-}" || "$QA_RUNNER_DEVICE_SERIAL" == "$DEVICE_SERIAL" ]] || fail "QA_RUNNER_DEVICE_SERIAL conflicts with the existing $ANDROID_CONFIG."
else
  SDK_ROOT="${ANDROID_SDK_ROOT:-$DEFAULT_SDK}"
  ADB_BIN="${QA_RUNNER_ADB:-$DEFAULT_ADB}"
  EMULATOR_BIN="${QA_RUNNER_EMULATOR_BIN:-$DEFAULT_EMULATOR}"
  AVD_NAME="${QA_RUNNER_EMULATOR_NAME:-$DEFAULT_AVD}"
  DEVICE_SERIAL="${QA_RUNNER_DEVICE_SERIAL:-$DEFAULT_SERIAL}"
  ADB_SOCKET="tcp:127.0.0.1:5037"
fi
[[ "$ADB_SOCKET" == "tcp:127.0.0.1:5037" ]] || fail "ADB_SERVER_SOCKET must remain tcp:127.0.0.1:5037."
[[ "$EMULATOR_USER" == "cggmumu" ]] || fail "The configured Emulator owner must remain cggmumu."
ANDROID_PATH="${ADB_BIN%/*}:${EMULATOR_BIN%/*}:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
EMULATOR_RECORD="$(getent passwd "$EMULATOR_USER")" || fail "Existing Emulator owner $EMULATOR_USER was not found; no account was created."
EMULATOR_HOME="$(cut -d: -f6 <<<"$EMULATOR_RECORD")"
[[ "$EMULATOR_HOME" == /* && -d "$EMULATOR_HOME" && ! -L "$EMULATOR_HOME" ]] || fail "$EMULATOR_USER has an invalid home directory."
[[ "$(stat -c '%U' "$EMULATOR_HOME")" == "$EMULATOR_USER" ]] || fail "$EMULATOR_HOME is not owned by $EMULATOR_USER; refusing to change it."
[[ -d "$EMULATOR_HOME/.android/avd" && ! -L "$EMULATOR_HOME/.android/avd" ]] || fail "Existing AVD directory is missing or unsafe; it will not be created or replaced."
[[ "$(stat -c '%U' "$EMULATOR_HOME/.android/avd")" == "$EMULATOR_USER" ]] || fail "Existing AVD directory is not owned by $EMULATOR_USER; refusing to change it."
[[ -c /dev/kvm && "$(stat -c '%U:%G' /dev/kvm)" == "root:kvm" ]] || fail "/dev/kvm is missing or is not root:kvm."
runuser -u "$EMULATOR_USER" -- test -r /dev/kvm -a -w /dev/kvm || fail "$EMULATOR_USER cannot access /dev/kvm; grant only the existing required kvm access. This installer will not add groups or change device permissions."
PYTHONPATH="$ROOT" /usr/bin/python3 "$ROOT/scripts/validate-android-environment.py" \
  --sdk-root "$SDK_ROOT" --adb "$ADB_BIN" --emulator "$EMULATOR_BIN" \
  --avd-name "$AVD_NAME" --home "$EMULATOR_HOME" --avd-root "$EMULATOR_HOME/.android/avd" \
  || fail "Android SDK/AVD preflight failed; no SDK or AVD was created."
for avd_file in "$EMULATOR_HOME/.android/avd/$AVD_NAME.ini" "$EMULATOR_HOME/.android/avd/$AVD_NAME.avd/config.ini"; do
  [[ "$(stat -c '%U' "$avd_file")" == "$EMULATOR_USER" ]] || fail "$avd_file is not owned by $EMULATOR_USER; refusing to alter the existing AVD."
done

ADB_LISTENERS="$(ss -ltnH '( sport = :5037 )')"
if [[ -n "$ADB_LISTENERS" ]]; then
  while read -r state recv_q send_q local_addr peer_addr process_info; do
    case "$local_addr" in
      127.0.0.1:5037|'[::1]:5037') ;;
      *) fail "ADB port 5037 is already exposed on $local_addr; refusing to change it." ;;
    esac
  done <<<"$ADB_LISTENERS"
fi

exec 9>/run/lock/qa-runner-install.lock
flock -n 9 || fail "Another install or upgrade is already running."
if [[ -e "$APP_ROOT" ]]; then
  [[ -d "$APP_ROOT" && ! -L "$APP_ROOT" && "$(stat -c '%U:%G' "$APP_ROOT")" == "root:root" ]] || fail "$APP_ROOT is not a root-owned real directory."
fi
if [[ -L "$APP_ROOT/current" ]]; then
  CURRENT_REAL="$(readlink -f "$APP_ROOT/current" || true)"
  [[ "$CURRENT_REAL" == "$APP_ROOT/releases/"* && -f "$CURRENT_REAL/VERSION" ]] || fail "$APP_ROOT/current points outside the managed releases."
  CURRENT_VERSION="$(tr -d '\r\n' < "$CURRENT_REAL/VERSION")"
  [[ "$CURRENT_VERSION" == "$VERSION" ]] || fail "Runner version $CURRENT_VERSION is already installed; use upgrade-gcp-runner.sh instead of install-gcp-runner.sh."
elif [[ -e "$APP_ROOT/current" ]]; then
  fail "$APP_ROOT/current exists but is not a symlink."
fi

TAILSCALE_IPS="$(tailscale ip -4 2>/dev/null || true)"
grep -Fxq "100.67.72.66" <<<"$TAILSCALE_IPS" || fail "Expected Tailscale address 100.67.72.66 is not assigned. No network or firewall settings were changed."

declare -A UNIT_MAP=(
  [qa-runner.service]="$ROOT/systemd/qa-runner.service"
  [qa-adb-server.service]="$ROOT/systemd/qa-adb-server.service"
  [qa-emulator.service]="$ROOT/systemd/qa-emulator.service"
  [qa-runner-cert-refresh.service]="$ROOT/systemd/qa-runner-cert-refresh.service"
  [qa-runner-cert-refresh.timer]="$ROOT/systemd/qa-runner-cert-refresh.timer"
  [qa-runner-healthcheck.service]="$ROOT/systemd/qa-runner-healthcheck.service"
  [qa-runner-healthcheck.timer]="$ROOT/systemd/qa-runner-healthcheck.timer"
)
for unit_name in "${!UNIT_MAP[@]}"; do
  target="/etc/systemd/system/$unit_name"
  source="${UNIT_MAP[$unit_name]}"
  if [[ -e "$target" || -L "$target" ]]; then
    [[ -f "$target" && ! -L "$target" ]] || fail "$target is not a regular unit file; refusing to overwrite VM configuration."
    cmp -s "$source" "$target" || fail "$target already exists with different content; use the upgrade script or review the VM configuration."
  fi
done

if [[ ! -e "$ANDROID_CONFIG" ]]; then
  install -o root -g root -m 0644 /dev/null "$ANDROID_CONFIG"
fi
PYTHONPATH="$ROOT" /usr/bin/python3 "$ROOT/scripts/merge-env-defaults.py" "$ANDROID_CONFIG" \
  --set "ANDROID_HOME=$SDK_ROOT" --set "ANDROID_SDK_ROOT=$SDK_ROOT" \
  --set "QA_RUNNER_ADB=$ADB_BIN" --set "QA_RUNNER_EMULATOR_BIN=$EMULATOR_BIN" \
  --set "QA_RUNNER_EMULATOR_NAME=$AVD_NAME" --set "QA_RUNNER_DEVICE_SERIAL=$DEVICE_SERIAL" \
  --set "ADB_SERVER_SOCKET=$ADB_SOCKET" --set "PATH=$ANDROID_PATH"
[[ "$(stat -c '%U:%G:%a' "$ANDROID_CONFIG")" == "root:root:644" ]] || fail "$ANDROID_CONFIG must remain root:root mode 0644."
/usr/bin/python3 - "$(read_android_setting PATH)" "$ADB_BIN" "$EMULATOR_BIN" <<'PY'
import os
import pathlib
import sys

configured = set(sys.argv[1].split(os.pathsep))
required = {str(pathlib.Path(path).parent) for path in sys.argv[2:]}
if not required.issubset(configured):
    raise SystemExit("Android PATH is missing a configured SDK tool directory; existing settings were preserved.")
PY

if ! getent group "$SERVICE_USER" >/dev/null; then
  groupadd --system "$SERVICE_USER"
fi
GROUP_RECORD="$(getent group "$SERVICE_USER")"
SERVICE_GID="$(cut -d: -f3 <<<"$GROUP_RECORD")"
GROUP_MEMBERS="$(cut -d: -f4 <<<"$GROUP_RECORD")"
[[ "$SERVICE_GID" =~ ^[0-9]+$ && "$SERVICE_GID" -lt 1000 ]] || fail "Existing qa-runner group is not a dedicated system group."
[[ -z "$GROUP_MEMBERS" || "$GROUP_MEMBERS" == "$SERVICE_USER" ]] || fail "Existing qa-runner group has other members; refusing to share runner credentials with them."
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --gid "$SERVICE_USER" --home-dir /var/lib/qa-runner --no-create-home --shell /usr/sbin/nologin "$SERVICE_USER"
else
  USER_RECORD="$(getent passwd "$SERVICE_USER")"
  USER_UID="$(cut -d: -f3 <<<"$USER_RECORD")"
  USER_GID="$(cut -d: -f4 <<<"$USER_RECORD")"
  USER_HOME="$(cut -d: -f6 <<<"$USER_RECORD")"
  USER_SHELL="$(cut -d: -f7 <<<"$USER_RECORD")"
  [[ "$USER_UID" =~ ^[0-9]+$ && "$USER_UID" -lt 1000 && "$USER_GID" == "$SERVICE_GID" && "$USER_HOME" == "/var/lib/qa-runner" && "$USER_SHELL" == "/usr/sbin/nologin" ]] || fail "Existing qa-runner account is not the expected dedicated system user."
  [[ "$(id -nG "$SERVICE_USER" | tr ' ' '\n' | sort -u)" == "$SERVICE_USER" ]] || fail "Existing qa-runner user has additional group membership; refusing to use it."
fi

ensure_directory() {
  local path="$1" expected_owner="$2" expected_group="$3" mode="$4"
  if [[ -e "$path" ]]; then
    [[ -d "$path" && ! -L "$path" ]] || fail "$path exists but is not a real directory."
    local actual
    actual="$(stat -c '%U:%G:%a' "$path")"
    [[ "$actual" == "$expected_owner:$expected_group:${mode#0}" ]] || fail "$path has $actual; expected $expected_owner:$expected_group:${mode#0}. Refusing to change existing ownership or permissions."
  else
    install -d -o "$expected_owner" -g "$expected_group" -m "$mode" "$path"
  fi
}

ensure_directory "$APP_ROOT" root root 0755
ensure_directory "$APP_ROOT/releases" root root 0755
ensure_directory "$CONFIG_ROOT" root "$SERVICE_USER" 0750
ensure_directory "$CONFIG_ROOT/tls" root "$SERVICE_USER" 0750
ensure_directory /var/lib/qa-runner "$SERVICE_USER" "$SERVICE_USER" 0750
ensure_directory /var/lib/qa-runner/evidence "$SERVICE_USER" "$SERVICE_USER" 0750
ensure_directory /var/lib/qa-runner/uploads "$SERVICE_USER" "$SERVICE_USER" 0750
ensure_directory /var/log/qa-runner "$SERVICE_USER" "$SERVICE_USER" 0750
ensure_directory /var/log/qa-runner-android "$EMULATOR_USER" "$EMULATOR_USER" 0750

ENV_FILE="$CONFIG_ROOT/runner.env"
if [[ ! -e "$ENV_FILE" ]]; then
  TOKEN="$(openssl rand -hex 32)"
  TEMP_ENV="$(mktemp "$CONFIG_ROOT/.runner.env.XXXXXX")"
  printf 'QA_RUNNER_TOKEN=%s\nQA_RUNNER_DEVICE_SERIAL=%s\nQA_RUNNER_EMULATOR_NAME=%s\nQA_RUNNER_MAX_APK_BYTES=1073741824\n' "$TOKEN" "$DEVICE_SERIAL" "$AVD_NAME" > "$TEMP_ENV"
  unset TOKEN
  install -o root -g "$SERVICE_USER" -m 0640 "$TEMP_ENV" "$ENV_FILE"
  rm -f -- "$TEMP_ENV"
else
  [[ -f "$ENV_FILE" && ! -L "$ENV_FILE" ]] || fail "$ENV_FILE is not a regular file."
  [[ "$(stat -c '%U:%G:%a' "$ENV_FILE")" == "root:$SERVICE_USER:640" ]] || fail "$ENV_FILE must be owned by root:$SERVICE_USER with mode 0640."
  token_count="$(grep -c '^QA_RUNNER_TOKEN=' "$ENV_FILE" || true)"
  token_value="$(sed -n 's/^QA_RUNNER_TOKEN=//p' "$ENV_FILE")"
  [[ "$token_count" == 1 && "$token_value" =~ ^[A-Za-z0-9_-]{40,}$ ]] || fail "$ENV_FILE has a missing or invalid token. It was not replaced."
  unset token_value
  existing_serial="$(read_runner_setting QA_RUNNER_DEVICE_SERIAL)"
  existing_avd="$(read_runner_setting QA_RUNNER_EMULATOR_NAME)"
  [[ -z "$existing_serial" || "$existing_serial" == "$DEVICE_SERIAL" ]] || fail "$ENV_FILE selects $existing_serial but the Android service is configured for $DEVICE_SERIAL; align the existing configs explicitly."
  [[ -z "$existing_avd" || "$existing_avd" == "$AVD_NAME" ]] || fail "$ENV_FILE selects AVD $existing_avd but the Android service is configured for $AVD_NAME; align the existing configs explicitly."
  PYTHONPATH="$ROOT" /usr/bin/python3 "$ROOT/scripts/merge-env-defaults.py" "$ENV_FILE" \
    --set "QA_RUNNER_DEVICE_SERIAL=$DEVICE_SERIAL" --replace-empty QA_RUNNER_DEVICE_SERIAL \
    --set "QA_RUNNER_EMULATOR_NAME=$AVD_NAME" --set "QA_RUNNER_MAX_APK_BYTES=1073741824"
  [[ "$(stat -c '%U:%G:%a' "$ENV_FILE")" == "root:$SERVICE_USER:640" ]] || fail "$ENV_FILE ownership or permissions changed unexpectedly."
fi

for unit_name in "${!UNIT_MAP[@]}"; do
  target="/etc/systemd/system/$unit_name"
  if [[ ! -e "$target" ]]; then
    install -o root -g root -m 0644 "${UNIT_MAP[$unit_name]}" "$target"
  fi
done
systemctl daemon-reload
bash "$ROOT/scripts/refresh-tailscale-cert.sh"
bash "$ROOT/scripts/upgrade-gcp-runner.sh" "$ROOT"

systemctl enable qa-adb-server.service qa-emulator.service
systemctl start qa-adb-server.service
systemctl start --no-block qa-emulator.service || echo "WARNING: Emulator start request did not complete; Runner API health is independent. Check qa-emulator.service and diagnostics." >&2
systemctl enable --now qa-runner-cert-refresh.timer qa-runner-healthcheck.timer
for attempt in {1..12}; do
  if bash "$ROOT/scripts/verify-gcp-runner.sh" --health-only; then
    echo "QA Runner $VERSION installed. API liveness is independent from Android readiness."
    echo "Emulator readiness: systemctl status qa-emulator.service; Android readiness: sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh"
    echo "The token remains in $ENV_FILE and was not printed. Existing SDK, AVD, TLS certificates, and Evidence were preserved."
    exit 0
  fi
  sleep 5
done
fail "Runner HTTPS health did not pass. Run scripts/diagnose-gcp-runner.sh for evidence."
