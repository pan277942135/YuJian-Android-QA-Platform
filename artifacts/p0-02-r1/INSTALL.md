# QA Runner 0.1.1 installation

This package reuses the existing Ubuntu 24.04 Android SDK at `/opt/android-sdk`, the `AIOrb_API36_Pixel2` AVD, and its existing owner `cggmumu`. It does not create or replace an SDK, system image, AVD, VM, firewall rule, or Tailscale policy.

Use the exact GitHub commit URL and SHA-256 in `reports/P0-02-R1_DEPLOYMENT_COMMANDS.md` to download and verify `qa-runner-deployment.zip`. Verify this ZIP before extraction using the published ZIP SHA-256. The ZIP's own `SHA256SUMS` checks its included tar.gz, tar.gz checksum file, and this installation guide.

After the ZIP is verified and extracted on the GCP VM, run:

```sh
sha256sum -c SHA256SUMS
tar -xzf qa-runner-0.1.1.tar.gz
cd qa-runner-0.1.1
sudo bash scripts/install-gcp-runner.sh
sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh --health-only
sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh
```

The first verification checks the Runner API and TLS while Android may still be booting. The full verification checks loopback-only ADB, Android boot readiness, Bearer authentication, and API 36. Do not disable TLS certificate validation. The installer will stop if the real SDK paths, existing AVD ownership, KVM access, or existing systemd configuration do not match its preflight checks; it does not expand `cggmumu` or `qa-runner` privileges.
