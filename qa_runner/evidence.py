"""Private, bounded evidence bundle storage and ZIP export."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from .errors import StorageLimitError


ALLOWED_ARTIFACTS = {
    "device.json", "screenshot.png", "logcat.txt", "recording.mp4",
    "job-result.json", "instrumentation.txt", "app-evidence.zip",
    "last_anr.txt", "thread_stacks.txt",
}


class EvidenceStore:
    def __init__(self, root: Path, retention_seconds: int = 2_592_000):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o750)
        self.retention_seconds = retention_seconds

    def prune_expired(self) -> None:
        now = time.time()
        cutoff = now - self.retention_seconds
        staging_cutoff = now - 3600
        for item in self.root.iterdir():
            try:
                age = item.stat(follow_symlinks=False).st_mtime
            except FileNotFoundError:
                continue
            if item.is_symlink():
                continue
            if item.is_dir() and self._is_id(item.name):
                if age < cutoff:
                    shutil.rmtree(item)
            elif (
                age < staging_cutoff
                and item.is_dir()
                and item.name.startswith(".")
                and item.name.endswith(".staging")
                and self._is_id(item.name[1:-8])
            ):
                shutil.rmtree(item)
            elif (
                age < staging_cutoff
                and item.is_file()
                and item.suffix == ".zip"
                and self._is_id(item.name[:36])
                and item.name[36:37] == "-"
                and re.fullmatch(r"[A-Za-z0-9_]{8}", item.name[37:-4])
            ):
                item.unlink(missing_ok=True)

    def create_bundle(self, artifacts: Mapping[str, bytes], metadata: dict) -> str:
        if not artifacts or any(name not in ALLOWED_ARTIFACTS for name in artifacts):
            raise ValueError("invalid evidence artifact set")
        self.prune_expired()
        required_bytes = sum(len(data) for data in artifacts.values()) + 64 * 1024 * 1024
        if shutil.disk_usage(self.root).free < required_bytes:
            raise StorageLimitError("Insufficient free disk space for evidence capture")
        evidence_id = str(uuid.uuid4())
        staging = self.root / f".{evidence_id}.staging"
        final = self.root / evidence_id
        staging.mkdir(mode=0o750)
        try:
            records = []
            for name, data in sorted(artifacts.items()):
                path = staging / name
                with path.open("xb") as output:
                    output.write(data)
                os.chmod(path, 0o640)
                records.append({"name": name, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            manifest = {
                "evidence_id": evidence_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "metadata": metadata,
                "artifacts": records,
            }
            manifest_path = staging / "manifest.json"
            with manifest_path.open("x", encoding="utf-8") as output:
                json.dump(manifest, output, sort_keys=True, indent=2)
                output.write("\n")
            os.chmod(manifest_path, 0o640)
            os.replace(staging, final)
            return evidence_id
        except Exception:
            for item in staging.iterdir() if staging.exists() else []:
                item.unlink(missing_ok=True)
            staging.rmdir() if staging.exists() else None
            raise

    def export_zip(self, evidence_id: str) -> Path | None:
        if not self._is_id(evidence_id):
            return None
        bundle = self.root / evidence_id
        if not bundle.is_dir() or bundle.is_symlink():
            return None
        bundle_bytes = sum(item.stat().st_size for item in bundle.iterdir() if item.is_file() and not item.is_symlink())
        if shutil.disk_usage(self.root).free < bundle_bytes + 64 * 1024 * 1024:
            raise StorageLimitError("Insufficient free disk space to export evidence ZIP")
        fd, zip_name = tempfile.mkstemp(prefix=f"{evidence_id}-", suffix=".zip", dir=self.root)
        os.close(fd)
        archive_path = Path(zip_name)
        try:
            with zipfile.ZipFile(archive_path, "w", allowZip64=True) as archive:
                for item in sorted(bundle.iterdir()):
                    if item.is_file() and not item.is_symlink() and (item.name == "manifest.json" or item.name in ALLOWED_ARTIFACTS):
                        compression = zipfile.ZIP_STORED if item.suffix in {".png", ".mp4"} else zipfile.ZIP_DEFLATED
                        archive.write(item, arcname=item.name, compress_type=compression)
            return archive_path
        except Exception:
            archive_path.unlink(missing_ok=True)
            raise

    @staticmethod
    def _is_id(value: str) -> bool:
        try:
            return str(uuid.UUID(value)) == value.lower()
        except (ValueError, AttributeError):
            return False
