#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

APP_ROOT="/opt/qa-runner"
PURGE=0
CONFIRM_PURGE=0
for arg in "$@"; do
  case "$arg" in
    --purge) PURGE=1 ;;
    --confirm-purge) CONFIRM_PURGE=1 ;;
    *) echo "Usage: $0 [--purge --confirm-purge]" >&2; exit 2 ;;
  esac
done
[[ ${EUID} -eq 0 ]] || { echo "Run as root on the GCP VM." >&2; exit 1; }
if [[ $PURGE -eq 1 && $CONFIRM_PURGE -ne 1 ]]; then
  echo "--purge deletes QA Runner configuration, the token, recordings, screenshots, uploads, and logs. Add --confirm-purge to proceed." >&2
  exit 2
fi

declare -A UNITS=(
  [qa-runner.service]=service
  [qa-runner-cert-refresh.service]=service
  [qa-runner-cert-refresh.timer]=timer
  [qa-runner-healthcheck.service]=service
  [qa-runner-healthcheck.timer]=timer
)
OWNED_INSTALL=0
if [[ -L "$APP_ROOT/current" ]]; then
  CURRENT_DIR="$(readlink -f "$APP_ROOT/current")"
  [[ "$CURRENT_DIR" == "$APP_ROOT/releases/"* && -d "$CURRENT_DIR/systemd" ]] || { echo "Current release is outside $APP_ROOT; refusing removal." >&2; exit 1; }
  OWNED_INSTALL=1
  for unit_name in "${!UNITS[@]}"; do
    target="/etc/systemd/system/$unit_name"
    if [[ -e "$target" ]] && ! cmp -s "$CURRENT_DIR/systemd/$unit_name" "$target"; then
      echo "$target differs from the installed release; refusing to remove modified systemd configuration." >&2
      exit 1
    fi
  done
fi
if [[ $OWNED_INSTALL -eq 0 ]]; then
  for unit_name in "${!UNITS[@]}"; do
    [[ ! -e "/etc/systemd/system/$unit_name" ]] || { echo "Runner unit exists but no verified current release is available; refusing to remove systemd configuration." >&2; exit 1; }
  done
fi
if [[ $PURGE -eq 1 ]]; then
  for path in /etc/qa-runner /var/lib/qa-runner /var/log/qa-runner; do
    if [[ -e "$path" ]]; then
      [[ -d "$path" && ! -L "$path" ]] || { echo "Refusing to purge non-directory $path." >&2; exit 1; }
      case "$path" in
        /etc/qa-runner) [[ "$(stat -c '%U:%G' "$path")" == "root:qa-runner" ]] || { echo "Unexpected owner on $path." >&2; exit 1; } ;;
        *) [[ "$(stat -c '%U:%G' "$path")" == "qa-runner:qa-runner" ]] || { echo "Unexpected owner on $path." >&2; exit 1; } ;;
      esac
    fi
  done
  if id -u qa-runner >/dev/null 2>&1; then
    USER_RECORD="$(getent passwd qa-runner)"
    [[ "$(cut -d: -f6 <<<"$USER_RECORD")" == "/var/lib/qa-runner" && "$(cut -d: -f7 <<<"$USER_RECORD")" == "/usr/sbin/nologin" ]] || { echo "Existing qa-runner account is not the dedicated runner user; leaving all data in place." >&2; exit 1; }
    [[ "$(id -nG qa-runner | tr ' ' '\n' | sort -u)" == "qa-runner" ]] || { echo "qa-runner has additional group membership; leaving all data in place." >&2; exit 1; }
  fi
  if getent group qa-runner >/dev/null; then
    GROUP_RECORD="$(getent group qa-runner)"
    GROUP_GID="$(cut -d: -f3 <<<"$GROUP_RECORD")"
    GROUP_MEMBERS="$(cut -d: -f4 <<<"$GROUP_RECORD")"
    OTHER_PRIMARY_USERS="$(getent passwd | awk -F: -v gid="$GROUP_GID" '$4 == gid && $1 != "qa-runner" { print $1 }')"
    [[ -z "$OTHER_PRIMARY_USERS" && ( -z "$GROUP_MEMBERS" || "$GROUP_MEMBERS" == "qa-runner" ) ]] || { echo "qa-runner group is shared; leaving all data and accounts in place." >&2; exit 1; }
  fi
fi

for unit_name in qa-runner-healthcheck.timer qa-runner-cert-refresh.timer qa-runner-healthcheck.service qa-runner-cert-refresh.service qa-runner.service; do
  if systemctl is-active --quiet "$unit_name"; then
    systemctl stop "$unit_name"
  fi
  if systemctl is-enabled --quiet "$unit_name"; then
    systemctl disable "$unit_name"
  fi
done

for unit_name in "${!UNITS[@]}"; do
  rm -f -- "/etc/systemd/system/$unit_name"
done
systemctl daemon-reload
for unit_name in "${!UNITS[@]}"; do
  systemctl reset-failed "$unit_name" >/dev/null 2>&1 || true
done

if [[ -L "$APP_ROOT/current" ]]; then
  CURRENT_DIR="$(readlink -f "$APP_ROOT/current")"
  [[ "$CURRENT_DIR" == "$APP_ROOT/releases/"* && -d "$CURRENT_DIR/systemd" ]] || { echo "Current release changed during uninstall; refusing to remove $APP_ROOT." >&2; exit 1; }
  rm -rf -- "$APP_ROOT"
fi

echo "QA Runner service and application code removed. Configuration, credentials, evidence, uploads, logs, user, and group were retained."
if [[ $PURGE -eq 1 ]]; then
  for path in /etc/qa-runner /var/lib/qa-runner /var/log/qa-runner; do
    [[ ! -e "$path" ]] || rm -rf -- "$path"
  done
  if id -u qa-runner >/dev/null 2>&1; then
    userdel qa-runner
  fi
  if getent group qa-runner >/dev/null; then
    groupdel qa-runner
  fi
  echo "Purged QA Runner configuration and evidence data."
fi
