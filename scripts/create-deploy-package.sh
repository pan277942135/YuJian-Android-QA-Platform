#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(tr -d '\r\n' < "$ROOT/VERSION")"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "VERSION must use major.minor.patch format." >&2; exit 1; }
bash "$ROOT/scripts/run-tests.sh"

OUTPUT_DIR="$ROOT/dist"
TEMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/qa-runner-package.XXXXXX")"
trap 'rm -rf -- "$TEMP_ROOT"' EXIT
PACKAGE_ROOT="$TEMP_ROOT/qa-runner-$VERSION"
mkdir -p "$PACKAGE_ROOT"
for item in VERSION README.md qa_runner tests docs scripts systemd reports; do
  [[ -e "$ROOT/$item" ]] && cp -a "$ROOT/$item" "$PACKAGE_ROOT/"
done
rm -f \
  "$PACKAGE_ROOT/reports/P0-02-R1.2_DEPLOYMENT_REPORT.md" \
  "$PACKAGE_ROOT/reports/P0-02-R1.2_RUNTIME_EVIDENCE.json"
find "$PACKAGE_ROOT" -type d -name __pycache__ -prune -exec rm -rf -- {} +
find "$PACKAGE_ROOT" -type f -name '*.py[co]' -delete
mkdir -p "$OUTPUT_DIR"
ARCHIVE="$OUTPUT_DIR/qa-runner-$VERSION.tar.gz"
tar --sort=name --mtime='UTC 1970-01-01' --owner=0 --group=0 --numeric-owner -C "$TEMP_ROOT" -cf - "qa-runner-$VERSION" | gzip -n > "$ARCHIVE"
chmod 0644 "$ARCHIVE"
sha256sum "$ARCHIVE" > "$ARCHIVE.sha256"
python3 - "$ARCHIVE" "$VERSION" <<'PY'
import re
import sys
import tarfile

archive_path, version = sys.argv[1], sys.argv[2]
required = {
    f"qa-runner-{version}/README.md",
    f"qa-runner-{version}/VERSION",
    f"qa-runner-{version}/reports/PHASE1_TEST_REPORT.md",
    f"qa-runner-{version}/reports/P0-02-R1_TEST_REPORT.md",
    f"qa-runner-{version}/reports/P0-02-R1.2_TEST_REPORT.md",
    f"qa-runner-{version}/reports/P0-02-R1.2_SECURITY_AUDIT.md",
    f"qa-runner-{version}/reports/P0-02-R1.2_FAILURE_REGISTER.md",
    f"qa-runner-{version}/reports/P0-04_API36_ANDROIDTEST_JOB_REPORT.md",
}
required.update(f"qa-runner-{version}/docs/{name}" for name in ("ARCHITECTURE.md", "DEPLOYMENT.md", "SECURITY.md", "API_CONTRACT.md"))
required.update(f"qa-runner-{version}/scripts/{name}" for name in (
    "install-gcp-runner.sh", "verify-gcp-runner.sh", "diagnose-gcp-runner.sh",
    "upgrade-gcp-runner.sh", "uninstall-gcp-runner.sh", "refresh-tailscale-cert.sh",
    "healthcheck-gcp-runner.sh", "run-tests.sh", "security-review.sh", "create-deploy-package.sh",
    "package-p0-02-r1.sh", "package-p0-02-r1.2.sh", "package-p0-04-api36.sh", "run-adb-server.sh", "merge-env-defaults.py",
    "read-android-config.py", "validate-android-environment.py",
))
required.update(f"qa-runner-{version}/systemd/{name}" for name in (
    "qa-runner.service", "qa-adb-server.service", "qa-emulator.service",
    "qa-runner-cert-refresh.service", "qa-runner-cert-refresh.timer",
    "qa-runner-healthcheck.service", "qa-runner-healthcheck.timer",
))
required.update(f"qa-runner-{version}/qa_runner/{name}" for name in (
    "__init__.py", "__main__.py", "app.py", "adb.py", "config.py", "errors.py", "evidence.py", "locking.py", "server.py",
    "deployment.py", "emulator_service.py", "androidtest_jobs.py",
))
required.update(f"qa-runner-{version}/tests/{name}" for name in ("__init__.py", "test_api.py", "test_components.py", "test_deployment.py", "test_tls.py"))
with tarfile.open(archive_path, "r:gz") as archive:
    members = archive.getmembers()
    names = {member.name for member in members}
    missing = sorted(required - names)
    if missing:
        raise SystemExit("Deployment package is missing required files: " + ", ".join(missing))
    for member in members:
        if not (member.isdir() or member.isfile()):
            raise SystemExit("Deployment package contains a link or special file: " + member.name)
        if "__pycache__" in member.name or member.name.endswith((".pyc", ".pyo", ".key", ".pem", ".p12")):
            raise SystemExit("Deployment package contains cache or private key material: " + member.name)
        if member.isfile() and member.size <= 2 * 1024 * 1024:
            source = archive.extractfile(member)
            content = source.read() if source else b""
            if re.search(rb"QA_RUNNER_TOKEN\s*=\s*[A-Fa-f0-9]{40,}", content):
                raise SystemExit("Deployment package contains a token literal: " + member.name)
    for name in required:
        if "/scripts/" in name and name.endswith(".sh"):
            member = archive.getmember(name)
            if not member.mode & 0o111:
                raise SystemExit("Deployment script is missing executable permission: " + name)
PY
echo "Created $ARCHIVE"
