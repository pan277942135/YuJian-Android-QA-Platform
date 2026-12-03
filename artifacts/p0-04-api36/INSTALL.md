# YuJian QA Runner 0.1.3

This package contains the fixed V1.4 API36 AndroidTest Job endpoint. It preserves the existing Tailscale-only HTTPS binding and bearer-token injection. It does not open public network ports, alter Tailscale ACLs, change the Android VM identity, or install a different emulator/system image.

## Verify package

```sh
sha256sum -c SHA256SUMS
tar -xzf qa-runner-0.1.3.tar.gz
cd qa-runner-0.1.3
```

## First installation

Use only if the existing VM has no Runner installation and the owner has authorized deployment:

```sh
sudo bash scripts/install-gcp-runner.sh
sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh
```

## Upgrade an existing Runner

```sh
sudo bash scripts/upgrade-gcp-runner.sh qa-runner-0.1.3
sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh
```

The installer/upgrade script keeps the current token and validates the Tailscale certificate, existing Android SDK/AVD, API36 emulator, and Runner security suite. The Job endpoint cannot be reached until the authorized Work-side network route and `QA_RUNNER_TOKEN` secret are configured. Never use `curl -k`, expose the token in logs, or open public TCP 22/8443.
