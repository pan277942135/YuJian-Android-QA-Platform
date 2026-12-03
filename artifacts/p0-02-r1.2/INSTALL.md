# QA Runner 0.1.2 installation package

This archive installs the QA Runner application and systemd units. It does not contain an API token, TLS private key, Android SDK, AVD, or runtime Evidence. The install script reuses the VM's existing Android 16 AVD and does not modify network policy.

Use the immutable Commit SHA recorded in `reports/P0-02-R1.2_DEPLOYMENT_REPORT.md` as `PACKAGE_COMMIT`. Keep normal TLS certificate verification enabled. Do not use `curl -k`.

```sh
set -euo pipefail
PACKAGE_COMMIT='<PACKAGE_COMMIT_FROM_DEPLOYMENT_REPORT>'
BASE_URL="https://raw.githubusercontent.com/pan277942135/YuJian-Android-QA-Platform/${PACKAGE_COMMIT}/artifacts/p0-02-r1.2"
WORK_DIR="$(mktemp -d /tmp/qa-runner-0.1.2.XXXXXX)"
curl --fail --show-error --silent --location "$BASE_URL/qa-runner-deployment.zip" -o "$WORK_DIR/qa-runner-deployment.zip"
curl --fail --show-error --silent --location "$BASE_URL/SHA256SUMS" -o "$WORK_DIR/SHA256SUMS"
grep ' qa-runner-deployment.zip$' "$WORK_DIR/SHA256SUMS" | (cd "$WORK_DIR" && sha256sum --check -)
unzip "$WORK_DIR/qa-runner-deployment.zip" -d "$WORK_DIR/unpacked"
cd "$WORK_DIR/unpacked"
sha256sum --check SHA256SUMS
tar -xzf qa-runner-0.1.2.tar.gz
cd qa-runner-0.1.2
sudo bash scripts/install-gcp-runner.sh
```

The installer requires root on the VM. It preserves the existing Token, TLS certificates, Evidence, Android SDK, and AVD. It does not start or stop the GCP VM and does not change GCP firewall or Tailscale ACL settings.

After installation, run:

```sh
sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh --health-only
sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh
sudo bash /opt/qa-runner/current/scripts/diagnose-gcp-runner.sh
```

`--health-only` checks Runner liveness and HTTPS certificate verification. The full check additionally requires the Emulator systemd service to be ready on Android API 36 and the authenticated device API to find `emulator-5554`.
