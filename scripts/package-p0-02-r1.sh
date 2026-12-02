#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(tr -d '\r\n' < "$ROOT/VERSION")"
[[ "$VERSION" == "0.1.1" ]] || { echo "P0-02 R1 package requires VERSION 0.1.1." >&2; exit 1; }
PACKAGE_DIR="$ROOT/artifacts/p0-02-r1"
INSTALL_GUIDE="$PACKAGE_DIR/INSTALL.md"
[[ -s "$INSTALL_GUIDE" ]] || { echo "Missing package installation guide: $INSTALL_GUIDE" >&2; exit 1; }

bash "$ROOT/scripts/create-deploy-package.sh"
ARCHIVE="$ROOT/dist/qa-runner-$VERSION.tar.gz"
[[ -s "$ARCHIVE" ]] || { echo "Missing generated deployment archive." >&2; exit 1; }

TEMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/qa-runner-p0-02-r1.XXXXXX")"
trap 'rm -rf -- "$TEMP_ROOT"' EXIT
INNER="$TEMP_ROOT/inner"
mkdir -m 0755 "$INNER"
TAR_NAME="qa-runner-$VERSION.tar.gz"
cp -- "$ARCHIVE" "$INNER/$TAR_NAME"
cp -- "$INSTALL_GUIDE" "$INNER/INSTALL.md"
(cd "$INNER" && sha256sum "$TAR_NAME" > "$TAR_NAME.sha256" && sha256sum INSTALL.md "$TAR_NAME" "$TAR_NAME.sha256" > SHA256SUMS)

python3 - "$INNER" "$TEMP_ROOT/qa-runner-deployment.zip" "$TAR_NAME" <<'PY'
import pathlib
import sys
import zipfile

source = pathlib.Path(sys.argv[1])
destination = pathlib.Path(sys.argv[2])
expected_tar = sys.argv[3]
names = ["INSTALL.md", "SHA256SUMS", expected_tar, expected_tar + ".sha256"]
with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
    for name in names:
        info = zipfile.ZipInfo(name, date_time=(2026, 12, 2, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.create_system = 3
        info.external_attr = (0o100644 & 0xFFFF) << 16
        archive.writestr(info, (source / name).read_bytes())
with zipfile.ZipFile(destination) as archive:
    if archive.testzip() is not None:
        raise SystemExit("ZIP integrity check failed")
    if set(archive.namelist()) != set(names):
        raise SystemExit("ZIP member manifest differs from the expected package layout")
PY

mkdir -p "$PACKAGE_DIR"
install -m 0644 "$TEMP_ROOT/qa-runner-deployment.zip" "$PACKAGE_DIR/qa-runner-deployment.zip"
install -m 0644 "$INNER/$TAR_NAME" "$PACKAGE_DIR/$TAR_NAME"
install -m 0644 "$INNER/$TAR_NAME.sha256" "$PACKAGE_DIR/$TAR_NAME.sha256"
(
  cd "$PACKAGE_DIR"
  sha256sum INSTALL.md "$TAR_NAME" "$TAR_NAME.sha256" qa-runner-deployment.zip > SHA256SUMS
  sha256sum --check SHA256SUMS
  python3 - "$TAR_NAME" <<'PY'
import pathlib
import sys
import tarfile

with tarfile.open(pathlib.Path(sys.argv[1]), "r:gz") as archive:
    if not archive.getmembers():
        raise SystemExit("Deployment tar.gz is empty")
PY
  python3 - qa-runner-deployment.zip <<'PY'
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1]) as archive:
    bad = archive.testzip()
    if bad:
        raise SystemExit("Corrupt ZIP member: " + bad)
    names = set(archive.namelist())
    if not {"INSTALL.md", "SHA256SUMS", "qa-runner-0.1.1.tar.gz", "qa-runner-0.1.1.tar.gz.sha256"}.issubset(names):
        raise SystemExit("Deployment ZIP is missing an installation file or checksum")
PY
)
echo "Created and verified $PACKAGE_DIR/qa-runner-deployment.zip"
