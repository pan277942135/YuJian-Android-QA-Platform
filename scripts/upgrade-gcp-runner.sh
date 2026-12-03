#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

APP_ROOT="/opt/qa-runner"
RELEASE_ROOT="$APP_ROOT/releases"
CURRENT="$APP_ROOT/current"
ANDROID_CONFIG="/etc/qa-runner-android.env"
RUNNER_CONFIG="/etc/qa-runner/runner.env"
EMULATOR_USER="cggmumu"
DEFAULT_SDK="/opt/android-sdk"
DEFAULT_ADB="/opt/android-sdk/platform-tools/adb"
DEFAULT_EMULATOR="/opt/android-sdk/emulator/emulator"
DEFAULT_AVD="AIOrb_API36_Pixel2"
DEFAULT_SERIAL="emulator-5554"
SOURCE=""
ALLOW_DOWNGRADE=0
TEMP_ROOT=""
STAGING=""
UNIT_BACKUP_ROOT=""
UNITS_APPLIED=0

for arg in "$@"; do
  case "$arg" in
    --allow-downgrade) ALLOW_DOWNGRADE=1 ;;
    *)
      [[ -z "$SOURCE" ]] || { echo "Usage: $0 [--allow-downgrade] [package-directory|package.tar.gz]" >&2; exit 2; }
      SOURCE="$arg"
      ;;
  esac
done
[[ -n "$SOURCE" ]] || SOURCE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

fail() { echo "ERROR: $*" >&2; exit 1; }
restore_units() {
  [[ $UNITS_APPLIED -eq 1 ]] || return 0
  for unit_name in "${UNIT_NAMES[@]}"; do
    target="/etc/systemd/system/$unit_name"
    backup="$UNIT_BACKUP_ROOT/$unit_name"
    if [[ -f "$backup" ]]; then
      restore_unit="/etc/systemd/system/.restore-${unit_name}.$$"
      cp -a "$backup" "$restore_unit"
      mv -Tf -- "$restore_unit" "$target"
    else
      rm -f -- "$target"
    fi
  done
  systemctl daemon-reload || true
  UNITS_APPLIED=0
}
cleanup() {
  restore_units
  [[ -z "$STAGING" ]] || rm -rf -- "$STAGING"
  [[ -z "$TEMP_ROOT" ]] || rm -rf -- "$TEMP_ROOT"
  [[ -z "$UNIT_BACKUP_ROOT" ]] || rm -rf -- "$UNIT_BACKUP_ROOT"
}
trap cleanup EXIT

[[ ${EUID} -eq 0 ]] || fail "Run this script as root on the GCP VM."
for command_name in python3 openssl curl tailscale systemctl install flock stat getent id runuser ss cmp readlink groupadd useradd sort tail find xargs sha256sum awk mktemp cp chown chmod mv ln rm cat grep sed tr cut; do
  command -v "$command_name" >/dev/null || fail "Required command is missing: $command_name"
done
if [[ -f "$SOURCE" ]]; then
  case "$SOURCE" in
    *.tar.gz|*.tgz) ;;
    *) fail "Package file must be a .tar.gz archive." ;;
  esac
  TEMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/qa-runner-upgrade.XXXXXX")"
  /usr/bin/python3 - "$SOURCE" "$TEMP_ROOT" <<'PY'
import pathlib
import shutil
import sys
import tarfile

archive_path = pathlib.Path(sys.argv[1])
destination = pathlib.Path(sys.argv[2]).resolve()
with tarfile.open(archive_path, "r:gz") as archive:
    members = archive.getmembers()
    if not members:
        raise SystemExit("Package archive is empty")
    roots = set()
    for member in members:
        path = pathlib.PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts or not path.parts:
            raise SystemExit("Unsafe package path")
        roots.add(path.parts[0])
        if not (member.isdir() or member.isfile()):
            raise SystemExit("Links and special files are not allowed in a deployment package")
        target = (destination / pathlib.Path(*path.parts)).resolve()
        if not target.is_relative_to(destination):
            raise SystemExit("Package entry escapes the extraction directory")
    if len(roots) != 1:
        raise SystemExit("Package must have one root directory")
    for member in members:
        target = destination / pathlib.Path(*pathlib.PurePosixPath(member.name).parts)
        if member.isdir():
            target.mkdir(parents=True, exist_ok=True, mode=0o755)
            target.chmod(0o755)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise SystemExit("Unable to read package entry")
            with source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
            target.chmod(0o755 if member.mode & 0o111 else 0o644)
    SOURCE = str(destination / next(iter(roots)))
    pathlib.Path(destination / ".package-root").write_text(SOURCE)
PY
  SOURCE="$(cat "$TEMP_ROOT/.package-root")"
fi

[[ -d "$SOURCE/qa_runner" && -d "$SOURCE/tests" && -d "$SOURCE/scripts" && -d "$SOURCE/systemd" && -f "$SOURCE/VERSION" ]] || fail "Source must contain qa_runner, tests, scripts, systemd, and VERSION."
VERSION="$(tr -d '\r\n' < "$SOURCE/VERSION")"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "VERSION must use major.minor.patch format."

read_android_setting() {
  local key="$1"
  PYTHONPATH="$SOURCE" /usr/bin/python3 - "$ANDROID_CONFIG" "$key" <<'PY'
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
  PYTHONPATH="$SOURCE" /usr/bin/python3 - "$RUNNER_CONFIG" "$key" <<'PY'
import sys
from qa_runner.deployment import read_env_file
values = read_env_file(sys.argv[1])
print(values.get(sys.argv[2], ""))
PY
}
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
else
  SDK_ROOT="${ANDROID_SDK_ROOT:-$DEFAULT_SDK}"
  ADB_BIN="${QA_RUNNER_ADB:-$DEFAULT_ADB}"
  EMULATOR_BIN="${QA_RUNNER_EMULATOR_BIN:-$DEFAULT_EMULATOR}"
  AVD_NAME="${QA_RUNNER_EMULATOR_NAME:-$DEFAULT_AVD}"
  DEVICE_SERIAL="${QA_RUNNER_DEVICE_SERIAL:-$DEFAULT_SERIAL}"
  ADB_SOCKET="tcp:127.0.0.1:5037"
fi
[[ "$ADB_SOCKET" == "tcp:127.0.0.1:5037" ]] || fail "ADB_SERVER_SOCKET must remain tcp:127.0.0.1:5037."
ANDROID_PATH="${ADB_BIN%/*}:${EMULATOR_BIN%/*}:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
EMULATOR_RECORD="$(getent passwd "$EMULATOR_USER")" || fail "Existing Emulator owner $EMULATOR_USER was not found; no account was created."
EMULATOR_HOME="$(cut -d: -f6 <<<"$EMULATOR_RECORD")"
[[ "$EMULATOR_HOME" == /* && -d "$EMULATOR_HOME" && ! -L "$EMULATOR_HOME" && "$(stat -c '%U' "$EMULATOR_HOME")" == "$EMULATOR_USER" ]] || fail "Existing home for $EMULATOR_USER is missing or unsafe."
[[ -d "$EMULATOR_HOME/.android/avd" && ! -L "$EMULATOR_HOME/.android/avd" && "$(stat -c '%U' "$EMULATOR_HOME/.android/avd")" == "$EMULATOR_USER" ]] || fail "Existing AVD directory is missing or not owned by $EMULATOR_USER."
[[ -c /dev/kvm && "$(stat -c '%U:%G' /dev/kvm)" == "root:kvm" ]] || fail "/dev/kvm is missing or is not root:kvm."
runuser -u "$EMULATOR_USER" -- test -r /dev/kvm -a -w /dev/kvm || fail "$EMULATOR_USER cannot access /dev/kvm; no group or device permissions were changed."
PYTHONPATH="$SOURCE" /usr/bin/python3 "$SOURCE/scripts/validate-android-environment.py" \
  --sdk-root "$SDK_ROOT" --adb "$ADB_BIN" --emulator "$EMULATOR_BIN" \
  --avd-name "$AVD_NAME" --home "$EMULATOR_HOME" --avd-root "$EMULATOR_HOME/.android/avd" \
  || fail "Android SDK/AVD preflight failed; existing Android files were not changed."
for avd_file in "$EMULATOR_HOME/.android/avd/$AVD_NAME.ini" "$EMULATOR_HOME/.android/avd/$AVD_NAME.avd/config.ini"; do
  [[ "$(stat -c '%U' "$avd_file")" == "$EMULATOR_USER" ]] || fail "$avd_file is not owned by $EMULATOR_USER."
done
[[ -d "$RELEASE_ROOT" && -L "$CURRENT" || ! -e "$CURRENT" ]] || fail "$CURRENT must be a symlink or absent."
[[ -d "$APP_ROOT" && ! -L "$APP_ROOT" && -d "$RELEASE_ROOT" && ! -L "$RELEASE_ROOT" ]] || fail "$RELEASE_ROOT is missing or is not a managed directory; run install-gcp-runner.sh first."
[[ "$(stat -c '%U:%G' "$APP_ROOT")" == "root:root" && "$(stat -c '%U:%G' "$RELEASE_ROOT")" == "root:root" ]] || fail "Application release directories must be owned by root:root."
exec 9>"$APP_ROOT/.upgrade.lock"
flock -n 9 || fail "Another upgrade is already running."
OLD_TARGET=""
CURRENT_REAL=""
if [[ -L "$CURRENT" ]]; then
  OLD_TARGET="$(readlink "$CURRENT")"
  CURRENT_REAL="$(readlink -f "$CURRENT" || true)"
  [[ "$CURRENT_REAL" == "$RELEASE_ROOT/"* && -d "$CURRENT_REAL/systemd" ]] || fail "$CURRENT points outside the managed release directory."
  CURRENT_VERSION="$(tr -d '\r\n' < "$CURRENT_REAL/VERSION")"
  if [[ "$VERSION" != "$CURRENT_VERSION" ]]; then
    HIGHEST_VERSION="$(printf '%s\n%s\n' "$VERSION" "$CURRENT_VERSION" | sort -V | tail -n 1)"
    if [[ "$HIGHEST_VERSION" == "$CURRENT_VERSION" && $ALLOW_DOWNGRADE -ne 1 ]]; then
      fail "Refusing downgrade from $CURRENT_VERSION to $VERSION; pass --allow-downgrade explicitly if intended."
    fi
  fi
fi
[[ -f /etc/systemd/system/qa-runner.service ]] || fail "qa-runner.service is not installed; run install-gcp-runner.sh first."
if [[ -e /var/log/qa-runner-android ]]; then
  [[ -d /var/log/qa-runner-android && ! -L /var/log/qa-runner-android && "$(stat -c '%U:%G:%a' /var/log/qa-runner-android)" == "$EMULATOR_USER:$EMULATOR_USER:750" ]] || fail "/var/log/qa-runner-android has unexpected ownership or permissions."
else
  install -d -o "$EMULATOR_USER" -g "$EMULATOR_USER" -m 0750 /var/log/qa-runner-android
fi

STAGING="$(mktemp -d "$RELEASE_ROOT/.staging-${VERSION}.XXXXXX")"
for item in VERSION README.md qa_runner tests docs scripts systemd reports; do
  [[ -e "$SOURCE/$item" ]] && cp -a "$SOURCE/$item" "$STAGING/"
done
find "$STAGING" -type d -name __pycache__ -prune -exec rm -rf -- {} +
find "$STAGING" -type f -name '*.py[co]' -delete
bash "$STAGING/scripts/run-tests.sh"
find "$STAGING" -type d -name __pycache__ -prune -exec rm -rf -- {} +
find "$STAGING" -type f -name '*.py[co]' -delete

if [[ ! -e "$ANDROID_CONFIG" ]]; then
  install -o root -g root -m 0644 /dev/null "$ANDROID_CONFIG"
fi
PYTHONPATH="$SOURCE" /usr/bin/python3 "$SOURCE/scripts/merge-env-defaults.py" "$ANDROID_CONFIG" \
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
[[ -f "$RUNNER_CONFIG" && ! -L "$RUNNER_CONFIG" && "$(stat -c '%U:%G:%a' "$RUNNER_CONFIG")" == "root:qa-runner:640" ]] || fail "$RUNNER_CONFIG is missing or has unexpected ownership/permissions; install the Runner before upgrading."
token_count="$(grep -c '^QA_RUNNER_TOKEN=' "$RUNNER_CONFIG" || true)"
token_value="$(sed -n 's/^QA_RUNNER_TOKEN=//p' "$RUNNER_CONFIG")"
[[ "$token_count" == 1 && "$token_value" =~ ^[A-Za-z0-9_-]{40,}$ ]] || fail "$RUNNER_CONFIG has a missing or invalid token; it was not replaced."
unset token_value
existing_serial="$(read_runner_setting QA_RUNNER_DEVICE_SERIAL)"
existing_avd="$(read_runner_setting QA_RUNNER_EMULATOR_NAME)"
[[ -z "$existing_serial" || "$existing_serial" == "$DEVICE_SERIAL" ]] || fail "$RUNNER_CONFIG selects $existing_serial but Android is configured for $DEVICE_SERIAL; align the existing configs explicitly."
[[ -z "$existing_avd" || "$existing_avd" == "$AVD_NAME" ]] || fail "$RUNNER_CONFIG selects AVD $existing_avd but Android is configured for $AVD_NAME; align the existing configs explicitly."
PYTHONPATH="$SOURCE" /usr/bin/python3 "$SOURCE/scripts/merge-env-defaults.py" "$RUNNER_CONFIG" \
  --set "QA_RUNNER_DEVICE_SERIAL=$DEVICE_SERIAL" --replace-empty QA_RUNNER_DEVICE_SERIAL \
  --set "QA_RUNNER_EMULATOR_NAME=$AVD_NAME" --set "QA_RUNNER_MAX_APK_BYTES=1073741824"
BUNDLE_HASH="$(cd "$STAGING" && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | awk '{print $1}')"
printf '%s\n' "$BUNDLE_HASH" > "$STAGING/.bundle-sha256"
chmod -R u=rwX,go=rX "$STAGING"
chown -R root:root "$STAGING"

RELEASE="$RELEASE_ROOT/$VERSION"
if [[ -e "$RELEASE" ]]; then
  [[ -d "$RELEASE" && -f "$RELEASE/.bundle-sha256" && "$(cat "$RELEASE/.bundle-sha256")" == "$BUNDLE_HASH" ]] || fail "Release $VERSION already exists with different content; increase VERSION instead of overwriting it."
  rm -rf -- "$STAGING"
  STAGING=""
else
  mv -- "$STAGING" "$RELEASE"
  STAGING=""
fi

if [[ "$OLD_TARGET" == "$RELEASE" ]]; then
  bash "$RELEASE/scripts/verify-gcp-runner.sh" --health-only
  echo "QA Runner $VERSION is already current; no restart was needed."
  exit 0
fi

UNIT_NAMES=(
  qa-runner.service
  qa-adb-server.service
  qa-emulator.service
  qa-runner-cert-refresh.service
  qa-runner-cert-refresh.timer
  qa-runner-healthcheck.service
  qa-runner-healthcheck.timer
)
UNIT_BACKUP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/qa-runner-unit-backup.XXXXXX")"
for unit_name in "${UNIT_NAMES[@]}"; do
  target="/etc/systemd/system/$unit_name"
  if [[ -e "$target" || -L "$target" ]]; then
    [[ -f "$target" && ! -L "$target" && "$(stat -c '%U:%G' "$target")" == "root:root" ]] || fail "$target is not a root-owned regular unit file."
    if [[ -n "$CURRENT_REAL" ]]; then
      cmp -s "$CURRENT_REAL/systemd/$unit_name" "$target" || fail "$target was modified outside the managed release; refusing to overwrite it."
    else
      cmp -s "$RELEASE/systemd/$unit_name" "$target" || fail "$target differs from the first release; refusing to overwrite it."
    fi
    cp -a "$target" "$UNIT_BACKUP_ROOT/$unit_name"
  else
    [[ -n "$CURRENT_REAL" ]] || fail "$target is missing; install the service before upgrading."
    : > "$UNIT_BACKUP_ROOT/.absent-$unit_name"
  fi
done

UNITS_APPLIED=1
UNITS_CHANGED=0
for unit_name in "${UNIT_NAMES[@]}"; do
  target="/etc/systemd/system/$unit_name"
  if [[ ! -f "$target" ]] || ! cmp -s "$RELEASE/systemd/$unit_name" "$target"; then
    staged_unit="/etc/systemd/system/.${unit_name}.$$"
    install -o root -g root -m 0644 "$RELEASE/systemd/$unit_name" "$staged_unit"
    mv -Tf -- "$staged_unit" "$target"
    UNITS_CHANGED=1
  fi
done
if [[ $UNITS_CHANGED -eq 1 ]] && ! systemctl daemon-reload; then
  restore_units
  fail "systemd rejected the updated unit files; previous unit files were restored."
fi

NEXT_LINK="$APP_ROOT/.current.$$"
ln -s "$RELEASE" "$NEXT_LINK"
mv -Tf -- "$NEXT_LINK" "$CURRENT"
if systemctl is-active --quiet qa-runner.service; then
  RESTART_COMMAND=restart
else
  RESTART_COMMAND=start
fi
if ! systemctl "$RESTART_COMMAND" qa-runner.service || ! bash "$RELEASE/scripts/verify-gcp-runner.sh" --health-only; then
  if [[ -n "$OLD_TARGET" ]]; then
    RESTORE_LINK="$APP_ROOT/.restore.$$"
    ln -s "$OLD_TARGET" "$RESTORE_LINK"
    mv -Tf -- "$RESTORE_LINK" "$CURRENT"
    restore_units
    systemctl restart qa-runner.service || true
  else
    rm -f -- "$CURRENT"
    systemctl stop qa-runner.service || true
  fi
  fail "Upgrade failed health verification; the previous release was restored."
fi
UNITS_APPLIED=0
if ! systemctl enable qa-adb-server.service qa-emulator.service; then
  echo "WARNING: Unable to enable the Android support services; Runner API liveness remains independent." >&2
else
  systemctl start --no-block qa-adb-server.service || echo "WARNING: ADB server is not ready yet; see qa-adb-server.service." >&2
  systemctl start --no-block qa-emulator.service || echo "WARNING: Emulator start is pending or failed; Runner API liveness remains independent." >&2
fi
echo "QA Runner upgraded to $VERSION."
