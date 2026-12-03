#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(tr -d '\r\n' < "$ROOT/VERSION")"
[[ "$VERSION" == "0.1.3" ]] || { echo "P0-04 package requires VERSION 0.1.3." >&2; exit 1; }
PACKAGE_DIR="$ROOT/artifacts/p0-04-api36"
INSTALL_GUIDE="$PACKAGE_DIR/INSTALL.md"
[[ -s "$INSTALL_GUIDE" ]] || { echo "Missing package installation guide: $INSTALL_GUIDE" >&2; exit 1; }

bash "$ROOT/scripts/create-deploy-package.sh"
ARCHIVE="$ROOT/dist/qa-runner-$VERSION.tar.gz"
[[ -s "$ARCHIVE" ]] || { echo "Missing generated deployment archive." >&2; exit 1; }

TEMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/qa-runner-p0-04.XXXXXX")"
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
tar_name = sys.argv[3]
names = ["INSTALL.md", "SHA256SUMS", tar_name, tar_name + ".sha256"]
with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
    for name in names:
        info = zipfile.ZipInfo(name, date_time=(2026, 12, 3, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.create_system = 3
        info.external_attr = (0o100644 & 0xFFFF) << 16
        archive.writestr(info, (source / name).read_bytes())
with zipfile.ZipFile(destination) as archive:
    if archive.testzip() is not None or set(archive.namelist()) != set(names):
        raise SystemExit("Deployment ZIP integrity or content manifest check failed")
PY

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
    names = {member.name for member in archive.getmembers()}
    required = {
        "qa-runner-0.1.3/qa_runner/androidtest_jobs.py",
        "qa-runner-0.1.3/reports/P0-04_API36_ANDROIDTEST_JOB_REPORT.md",
        "qa-runner-0.1.3/docs/API_CONTRACT.md",
    }
    if not required.issubset(names):
        raise SystemExit("Deployment tarball is missing the fixed Job module, report, or API contract")
PY
  python3 - qa-runner-deployment.zip <<'PY'
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1]) as archive:
    expected = {"INSTALL.md", "SHA256SUMS", "qa-runner-0.1.3.tar.gz", "qa-runner-0.1.3.tar.gz.sha256"}
    if archive.testzip() is not None or set(archive.namelist()) != expected:
        raise SystemExit("Deployment ZIP is corrupt or incomplete")
PY
)
echo "Created and verified $PACKAGE_DIR/qa-runner-deployment.zip"
