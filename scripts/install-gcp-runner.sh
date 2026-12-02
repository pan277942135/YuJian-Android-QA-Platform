#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_ROOT="/opt/qa-runner"
CONFIG_ROOT="/etc/qa-runner"
SERVICE_USER="qa-runner"
VERSION="$(tr -d '\r\n' < "$ROOT/VERSION")"

fail() { echo "ERROR: $*" >&2; exit 1; }
[[ ${EUID} -eq 0 ]] || fail "Run this script as root on the GCP VM."
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "Invalid VERSION file."
for command_name in python3 adb tailscale openssl curl systemctl install groupadd useradd getent id flock; do
  command -v "$command_name" >/dev/null || fail "Required command is missing: $command_name"
done
command -v flock >/dev/null || fail "Required command is missing: flock"
[[ "$(command -v adb)" == "/usr/bin/adb" ]] || fail "ADB is installed outside /usr/bin/adb; review the systemd unit before deployment."
[[ -d "$ROOT/qa_runner" && -d "$ROOT/tests" && -d "$ROOT/systemd" ]] || fail "Run from the complete QA Runner deployment package."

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
    cmp -s "$source" "$target" || fail "$target already exists with different content; refusing to overwrite VM configuration."
  fi
done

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

ENV_FILE="$CONFIG_ROOT/runner.env"
if [[ ! -e "$ENV_FILE" ]]; then
  TOKEN="$(openssl rand -hex 32)"
  TEMP_ENV="$(mktemp "$CONFIG_ROOT/.runner.env.XXXXXX")"
  printf 'QA_RUNNER_TOKEN=%s\nQA_RUNNER_DEVICE_SERIAL=\nQA_RUNNER_MAX_APK_BYTES=1073741824\n' "$TOKEN" > "$TEMP_ENV"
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
systemctl enable --now qa-runner-cert-refresh.timer qa-runner-healthcheck.timer
for attempt in {1..12}; do
  if bash "$ROOT/scripts/verify-gcp-runner.sh" --health-only; then
    echo "QA Runner installation completed. The Bearer token is stored at $ENV_FILE and was not printed."
    exit 0
  fi
  sleep 5
done
fail "Service did not pass the HTTPS health check. Run scripts/diagnose-gcp-runner.sh for evidence."
