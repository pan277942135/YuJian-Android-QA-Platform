"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .deployment import DEFAULT_ADB_PATH, DEFAULT_DEVICE_SERIAL


TAILSCALE_IPV4 = ipaddress.ip_network("100.64.0.0/10")


def _int_env(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc


@dataclass(frozen=True)
class Settings:
    token: str
    bind_addr: str = "100.67.72.66"
    port: int = 8443
    cert_file: Path = Path("/etc/qa-runner/tls/current/tls.crt")
    key_file: Path = Path("/etc/qa-runner/tls/current/tls.key")
    adb_path: str = DEFAULT_ADB_PATH
    device_serial: str | None = None
    emulator_name: str = "AIOrb_API36_Pixel2"
    evidence_dir: Path = Path("/var/lib/qa-runner/evidence")
    upload_dir: Path = Path("/var/lib/qa-runner/uploads")
    lock_file: Path = Path("/run/qa-runner/adb.lock")
    log_file: Path = Path("/var/log/qa-runner/qa-runner.log")
    max_apk_bytes: int = 1_073_741_824
    upload_retention_seconds: int = 604_800
    evidence_retention_seconds: int = 2_592_000

    @classmethod
    def from_env(cls) -> "Settings":
        token = os.environ.get("QA_RUNNER_TOKEN", "")
        if not token:
            raise ValueError("QA_RUNNER_TOKEN is required")
        return cls(
            token=token,
            bind_addr=os.environ.get("QA_RUNNER_BIND_ADDR", "100.67.72.66"),
            port=_int_env("QA_RUNNER_PORT", 8443),
            cert_file=Path(os.environ.get("QA_RUNNER_CERT_FILE", "/etc/qa-runner/tls/current/tls.crt")),
            key_file=Path(os.environ.get("QA_RUNNER_KEY_FILE", "/etc/qa-runner/tls/current/tls.key")),
            adb_path=os.environ.get("QA_RUNNER_ADB", DEFAULT_ADB_PATH),
            device_serial=os.environ.get("QA_RUNNER_DEVICE_SERIAL", DEFAULT_DEVICE_SERIAL) or DEFAULT_DEVICE_SERIAL,
            emulator_name=os.environ.get("QA_RUNNER_EMULATOR_NAME", "AIOrb_API36_Pixel2"),
            evidence_dir=Path(os.environ.get("QA_RUNNER_EVIDENCE_DIR", "/var/lib/qa-runner/evidence")),
            upload_dir=Path(os.environ.get("QA_RUNNER_UPLOAD_DIR", "/var/lib/qa-runner/uploads")),
            lock_file=Path(os.environ.get("QA_RUNNER_LOCK_FILE", "/run/qa-runner/adb.lock")),
            log_file=Path(os.environ.get("QA_RUNNER_LOG_FILE", "/var/log/qa-runner/qa-runner.log")),
            max_apk_bytes=_int_env("QA_RUNNER_MAX_APK_BYTES", 1_073_741_824),
            upload_retention_seconds=_int_env("QA_RUNNER_UPLOAD_RETENTION_SECONDS", 604_800),
            evidence_retention_seconds=_int_env("QA_RUNNER_EVIDENCE_RETENTION_SECONDS", 2_592_000),
        )

    def validate_production(self) -> None:
        try:
            address = ipaddress.ip_address(self.bind_addr)
        except ValueError as exc:
            raise ValueError("QA_RUNNER_BIND_ADDR must be a Tailscale IPv4 address") from exc
        if address.version != 4 or address not in TAILSCALE_IPV4:
            raise ValueError("QA Runner must bind to an address in the Tailscale IPv4 range 100.64.0.0/10")
        if self.port != 8443:
            raise ValueError("QA Runner must use TCP port 8443")
        if not Path(self.adb_path).is_absolute():
            raise ValueError("QA_RUNNER_ADB must be an absolute executable path")
        if not re.fullmatch(r"[A-Za-z0-9_-]{40,}", self.token):
            raise ValueError("QA_RUNNER_TOKEN must be at least 40 ASCII characters")
        if self.max_apk_bytes < 1 or self.max_apk_bytes > 4_294_967_296:
            raise ValueError("QA_RUNNER_MAX_APK_BYTES must be between 1 byte and 4 GiB")
        if self.upload_retention_seconds < 3_600 or self.evidence_retention_seconds < 3_600:
            raise ValueError("Artifact retention must be at least one hour")
        if not self.cert_file.is_file() or not self.key_file.is_file():
            raise ValueError("Tailscale TLS certificate and key files must exist")
