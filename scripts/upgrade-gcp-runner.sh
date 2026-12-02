#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

APP_ROOT="/opt/qa-runner"
RELEASE_ROOT="$APP_ROOT/releases"
CURRENT="$APP_ROOT/current"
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
command -v flock >/dev/null || fail "Required command is missing: flock"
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

STAGING="$(mktemp -d "$RELEASE_ROOT/.staging-${VERSION}.XXXXXX")"
for item in VERSION README.md qa_runner tests docs scripts systemd reports; do
  [[ -e "$SOURCE/$item" ]] && cp -a "$SOURCE/$item" "$STAGING/"
done
find "$STAGING" -type d -name __pycache__ -prune -exec rm -rf -- {} +
find "$STAGING" -type f -name '*.py[co]' -delete
bash "$STAGING/scripts/run-tests.sh"
find "$STAGING" -type d -name __pycache__ -prune -exec rm -rf -- {} +
find "$STAGING" -type f -name '*.py[co]' -delete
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
echo "QA Runner upgraded to $VERSION."
